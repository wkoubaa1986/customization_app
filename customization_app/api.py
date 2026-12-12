import html
import re
import hashlib
import json
from datetime import datetime

import frappe
from frappe import _
from frappe.utils import flt


# ---------------------------------------------------------------------------
# Tache de travail — couleur (SOURCE DE VÉRITÉ UNIQUE)
# Tout calcul de couleur passe par compute_tache_color(). Le serveur tranche
# (before_save) ; le JS ne fait que l'aperçu. Ordre de priorité :
#   statut (Completed/Cancelled) > partenaire > prospection > staff > défaut
# ---------------------------------------------------------------------------
PARTNER_USER = "economiqaquasolutions23@gmail.com"

STAFF_COLORS = {
    "HR-EMP-00001": "#449CF0",
    "HR-EMP-00002": "#ECAD4B",
    "HR-EMP-00003": "#AA00AA",
    "HR-EMP-00004": "#761ACB",
    "HR-EMP-00005": "#CB2929",
    "HR-EMP-00006": "#ED6396",
    "HR-EMP-00007": "#888c89",
    "HR-EMP-00008": "#37fab2",
    "HR-EMP-00009": "#e6f542",
    # Akram. Sans entrée ici, il tombait sur STAFF_COLOR_DEFAULT et se
    # confondait donc avec HR-EMP-00007, qui porte exactement ce gris.
    "HR-EMP-00010": "#FFD400",
    # Arrivés le 28/09/2026. Deux teintes foncées absentes du barème : le vert
    # est pris par « Completed », le cyan par le partenaire, le bleu clair par
    # HR-EMP-00001 — d'où un sarcelle et un brun, lisibles avec du texte blanc.
    "HR-EMP-00011": "#0F766E",   # Salma Ben Saïd — sarcelle
    "HR-EMP-00012": "#8B4513",   # Hedi Ibidhi — brun
}
STAFF_COLOR_DEFAULT = "#888c89"
STATUS_COLORS = {"Completed": "#32CD32", "Cancelled": "#DCDCDC"}
PARTNER_COLOR = "#29def2"


# `details_adresse` est un champ Data : MariaDB refuse au-delà de 140 caractères
# (« Valeur trop grande pour le champ »). Les dialogues et Client Scripts y
# composaient une adresse sur plusieurs lignes, ce qui faisait échouer
# l'enregistrement du rendez-vous dès que l'adresse était un peu bavarde.
DETAILS_ADRESSE_MAX = 140


def compacter_details_adresse(texte, limite=DETAILS_ADRESSE_MAX):
    """Ramène un détail d'adresse à UNE ligne d'au plus `limite` caractères.

    Les sauts de ligne deviennent des virgules ; ce qui dépasse est coupé.
    Une valeur vide ou déjà courte est rendue telle quelle — ce garde-fou ne
    doit rien réécrire quand il n'y a rien à corriger.
    """
    if not texte:
        return texte
    morceaux = [m.strip() for m in str(texte).replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    compact = ", ".join(m for m in morceaux if m)
    if len(compact) <= limite:
        return compact
    return compact[:limite].rstrip(" ,")


def _address_google_map(address):
    """Lien Google Map de l'adresse (champ custom_lien_google_map), ou None."""
    if not address:
        return None
    return (frappe.db.get_value("Address", address, "custom_lien_google_map") or "").strip() or None


def _customer_phone(customer):
    """Téléphone du client (champ custom_liste_telephone), ou None."""
    if not customer:
        return None
    return (frappe.db.get_value("Customer", customer, "custom_liste_telephone") or "").strip() or None


MAIN_OEUVRE_GROUP = "Main d’œuvre"  # apostrophe typographique (comme en base)


@frappe.whitelist()
def partner_finalize_order(task):
    """Finalisation d'une Tache de travail partenaire (HR-EMP-00007), exécutée
    EN ARRIÈRE-PLAN en tant qu'Administrator (le partenaire n'a pas les
    permissions Payment Entry / Delivery Note). Étapes :
      1. valide (submit) la commande si elle est en brouillon → déclenche la
         génération des paiements via les Server Scripts de la Sales Order ;
      2. consolide tous les BL de la commande en UN seul BL « Main d'œuvre »
         au total HT (sinon ligne M-I-OD non liée).
    Enqueuée par le Server Script « Autorisation Sales order partenaire » à la
    fermeture de la tâche (enqueue_after_commit)."""
    from customization_app.reposting_bl_supprime import avant_suppression

    frappe.set_user("Administrator")

    doc = frappe.get_doc("Tache de travail", task)
    # Garde : uniquement les tâches partenaire fermées avec une commande.
    if doc.custom_choix_du_staff != "HR-EMP-00007":
        return
    if doc.status != "Completed":
        return
    so_name = doc.commande_client
    if not so_name:
        return

    so = frappe.get_doc("Sales Order", so_name)

    # 1) Valider la commande AVANT de créer le BL.
    if so.docstatus == 0:
        so.submit()
        so.reload()

    # 2) Article Main d'œuvre de la commande (sinon fallback M-I-OD).
    mo_code = mo_row = None
    for it in so.items:
        if frappe.db.get_value("Item", it.item_code, "item_group") == MAIN_OEUVRE_GROUP:
            mo_code, mo_row = it.item_code, it.name
            break
    total = so.total

    # Sécurité : la commande doit avoir un article Main d'œuvre (garanti par le
    # contrôle bloquant à la fermeture). Sinon, on ne crée pas de BL.
    if not mo_code:
        frappe.log_error(
            "Commande " + so_name + " sans article Main d'œuvre — BL non créé",
            "partner_finalize_order",
        )
        return

    # 3) BL existants de la commande → annuler puis supprimer.
    bls = frappe.db.sql(
        """
        SELECT DISTINCT dn.name
        FROM `tabDelivery Note` dn
        LEFT JOIN `tabDelivery Note Item` dni ON dni.parent = dn.name
        WHERE (dni.against_sales_order = %(so)s OR dn.custom_commande = %(so)s)
          AND dn.docstatus IN (0, 1)
        """,
        {"so": so_name},
        as_dict=True,
    )
    last_bl = None
    to_delete = []
    for row in bls:
        bl = frappe.get_doc("Delivery Note", row.name)
        last_bl = bl
        if bl.docstatus == 1:
            bl.cancel()
            # Le BL va être supprimé : son repost de valorisation « Transaction » échouerait
            # (« not found ») ; on le remplace par des reposts par article/entrepôt (reposting_bl_supprime).
            avant_suppression(bl)
        to_delete.append(bl.name)

    # 4) BL consolidé : une ligne au total HT.
    dn = frappe.new_doc("Delivery Note")
    if last_bl is not None:
        dn.customer = last_bl.customer
        dn.set_posting_time = 1
        dn.posting_date = last_bl.posting_date
        dn.posting_time = last_bl.posting_time
        # Il remplace un BL déjà validé : il en garde la date (exception à date_bl, « date = jour de validation »).
        dn.flags.garder_date = True
        dn.selling_price_list = last_bl.selling_price_list
    else:
        dn.customer = so.customer
    dn.ignore_pricing_rule = 1
    # Lien vers la commande (champ custom) : ERPNext interdit against_sales_order
    # sans so_detail correspondant ; on relie donc via ce champ, visible et filtrable.
    dn.custom_commande = so_name
    # La commande a forcément un article Main d'œuvre (contrôle bloquant à la
    # fermeture) → BL lié nativement (against_sales_order + so_detail) → visible
    # dans l'onglet Connexions de la commande.
    item = {
        "qty": 1,
        "rate": total / 1.19,
        "item_code": mo_code,
        "against_sales_order": so_name,
        "so_detail": mo_row,
    }
    dn.append("items", item)
    dn.flags.ignore_mandatory = True
    dn.insert()
    dn.submit()

    # Trace côté commande (timeline) pour voir le BL depuis le Sales Order.
    try:
        so.add_comment("Comment", "BL consolidé créé : " + dn.name)
    except Exception:
        pass

    # 5) Supprimer les anciens BL.
    for name in to_delete:
        frappe.delete_doc("Delivery Note", name, force=True)

    frappe.db.commit()


ICONES_INTERVENTION = {
    "Entretien": "🔧 ", "Installation": "🔨 ", "Réparation": "🧰 ", "Livraison": "🚐 ", "Visite": "🚗 ",
    "Autre": "☕ ", "Tournée commerciale": "🧭 ", "Prospection": "📞 ",
}


def composer_titre(doc) -> str:
    """Le titre affiché sur le calendrier, comme le compose le formulaire (update_title_and_color) :
    « Secteur 1\\n🔧 Entretien: Client: X\\nJamel Aloui », « Annulé!!! … », « terminé!!! … ».
    Sans client (tournée commerciale), le sujet tient lieu de client."""
    genre = doc.get("custom_type_dintervention") or ""
    icone = ICONES_INTERVENTION.get(genre, "☕ ")
    client = doc.get("custom_client") or ""
    if not client and genre in ("Tournée commerciale", "Prospection"):
        sujet = (doc.get("subject") or "").split("—", 1)[-1].strip()
        titre = "%s%s%s\n%s" % (icone, genre, ": " + sujet if sujet else "", doc.get("custom_employé") or "")
    else:
        titre = "%s%s: Client: %s\n%s" % (icone, genre, client, doc.get("custom_employé") or "")
    statut = doc.get("status") or ""
    if statut == "Cancelled":
        return "Annulé!!!\n" + titre
    if statut == "Completed":
        return "terminé!!!\n" + titre
    return "%s\n%s" % (doc.get("secteur") or "", titre)


def compute_tache_color(doc):
    """Couleur unique d'une Tache de travail.
    Priorité : statut (Completed/Cancelled) > tâche créée par le partenaire (cyan)
    > prospection au téléphone > couleur par employé > défaut.

    ⚠️ LE CYAN MARQUE QUI A PRIS LE RENDEZ-VOUS, PAS QUI A CRÉÉ LE CLIENT.
    La règle précédente regardait l'`owner` du CLIENT : dès qu'un client avait été
    saisi un jour par le compte partenaire, TOUS ses rendez-vous viraient au cyan,
    y compris ceux que le magasin prenait depuis la commande. Le planning ne disait
    donc plus à quel technicien la tâche revenait — le seul usage de la couleur.
    On regarde désormais l'`owner` de la TÂCHE."""
    status = doc.get("status") or ""
    if status in STATUS_COLORS:
        return STATUS_COLORS[status]
    if doc.get("owner") == PARTNER_USER:
        return PARTNER_COLOR
    if doc.get("custom_type_dintervention") == "Prospection":
        return "#036E80"
    employe = doc.get("custom_choix_du_staff")
    # Couleur de la FICHE (choisie à l'arrivée d'un technicien, 10/11/2026) avant le barème ; pour un
    # sous-traitant sans couleur, celle de la palette (sous_traitant.py) — jamais le gris partagé.
    try:
        from customization_app.sous_traitant import couleur_calendrier
        couleur = couleur_calendrier(employe)
        if couleur:
            return couleur
    except Exception:
        pass
    return STAFF_COLORS.get(employe, STAFF_COLOR_DEFAULT)


@frappe.whitelist()
def recolorer_taches_partenaire(days=7):
    """Réaligne la couleur des tâches OUVERTES créées par le partenaire ces
    `days` derniers jours sur compute_tache_color.

    Appelée par le Server Script planifié « ajuster rendez vous pris par
    partenaire » via frappe.call : le barème de couleurs vit ici et nulle part
    ailleurs. L'ancienne copie locale du barème dans ce script avait dérivé
    (HR-EMP-00010 absent) et re-grisait chaque nuit les tâches d'Akram.
    """
    frappe.only_for("System Manager")

    depuis = frappe.utils.add_to_date(frappe.utils.now_datetime(), days=-int(days))
    taches = frappe.get_all(
        "Tache de travail",
        filters={
            "owner": PARTNER_USER,
            "creation": [">=", depuis],
            "status": ["not in", ["Completed", "Cancelled"]],
        },
        # « owner » est indispensable : sans lui compute_tache_color ne voit pas
        # le partenaire et repeindrait chaque nuit ses tâches en couleur staff.
        fields=["name", "color", "status", "custom_choix_du_staff", "custom_client",
                "owner"],
    )

    recolorees = []
    for t in taches:
        voulu = compute_tache_color(t)
        if (t.color or "") != voulu:
            frappe.db.set_value(
                "Tache de travail", t.name, "color", voulu, update_modified=False
            )
            recolorees.append(f"{t.name} -> {voulu}")
    return recolorees


@frappe.whitelist()
def get_custom_tache_events(start, end, filters=None):
    # Define the field mapping for your custom "Tache de travail" doctype
    field_map = frappe._dict({
        "start": "starts_on",     # Field for the start date of the event
        "end": "ends_on",         # Field for the end date of the event
        "title": "titre",         # Title of the event
        "color": "color"          # Color field for the event
    })

    # List of fields to be retrieved from the "Tache de travail" doctype
    fields = [
        field_map.start, field_map.end, field_map.title, "name", field_map.color,
        "custom_choix_du_staff", "custom_employé", "custom_client", "nom_client","custom_type_dintervention",
        "status", "toute_la_journée", "custom_reservation_app","secteur","tel","details_adresse","info_secteur","google_map",
        "subject","raison_annulation","rapport_visite","commande_client",
        # « owner » sert au calcul de repli de la couleur (cf. plus bas).
        "owner"
    ]
    # Épingles de l'optimisation des tournées (18/10/2026 : repère 🕘 / 👤 / 📌 sur l'événement du calendrier).
    fields += [c for c in ("custom_tournee_fixe", "custom_employe_fixe") if frappe.db.has_column("Tache de travail", c)]

    # If filters are passed, use them; otherwise, default to an empty list
    filters = json.loads(filters) if filters else []

    # Add conditions to filter events within the date range
    start_date = "ifnull(%s, '0001-01-01 00:00:00')" % field_map.start
    end_date = "ifnull(%s, '2199-12-31 00:00:00')" % field_map.end

    filters += [
        ['Tache de travail', start_date, '<=', end],  # Events should start before or on the end date
        ['Tache de travail', end_date, '>=', start]   # Events should end after or on the start date
    ]

    # Ensure that all necessary fields are unique and avoid any duplicates
    fields = list({field for field in fields if field})
    # print(fields)
    
    # Retrieve events from the "Tache de travail" doctype using the filters and fields
    events = frappe.get_list('Tache de travail', fields=fields, filters=filters)

    # Vérification de stock ANNULÉE (fiche annulée par le responsable ou par le planificateur) : sa tâche
    # disparaît du calendrier au lieu de rester en grisé comme une intervention annulée (demande 02/11/2026).
    annulees = [e.name for e in events if e.get("status") == "Cancelled"]
    if annulees:
        verifs = set(frappe.db.sql_list("""select tache_employe from `tabVerification Stock` where tache_employe in %(t)s
                                           union select tache_responsable from `tabVerification Stock`
                                           where tache_responsable in %(t)s""", {"t": annulees}))
        events = [e for e in events if e.name not in verifs]

    # Add the custom logic for checking all-day events
    for event in events:
        # Calculate the duration of the event in hours
        if event.get('starts_on') and event.get('ends_on'):
            start_time = frappe.utils.get_datetime(event['starts_on'])
            end_time = frappe.utils.get_datetime(event['ends_on'])
            duration = (end_time - start_time).total_seconds() / 3600  # Convert duration to hours
            
            # Check if the event duration is greater than 7 hours or if 'toute_la_journée' is checked
            if duration > 7 or event.get('toute_la_journée'):
                event['all_day'] = 1
            else:
                event['all_day'] = 0

        # Couleur de repli : une tâche dont la colonne `color` est vide (créée
        # avant la règle serveur, ou par un chemin qui ne passe pas par
        # before_save) s'affichait dans le bleu par défaut de Frappe, identique
        # pour tout le monde. On recalcule alors la couleur à l'affichage.
        if not event.get(field_map.color):
            event[field_map.color] = compute_tache_color(event)

    _annoter_aramex(events)
    _ajouter_reunions(events, start, end, filters)
    # Jours fériés (19/10/2026) : bande grise sur la journée, pour tout le monde.
    from customization_app.jours_feries import evenements_calendrier
    events.extend(evenements_calendrier(frappe.utils.getdate(start), frappe.utils.getdate(end)))
    # print(events)
    return events


# Les réunions d'équipe du Suivi d'activité (19/10/2026) s'affichent dans le Calendrier de travail : un clic ouvre
# la réunion dans la page Suivi d'activité (pas la fiche Tache) ; depuis le 02/11/2026 une réunion prévue se glisse
# sur un autre jour (reunion_activite.deplacer), les responsables seulement.
COULEUR_REUNION = "#dc2626"            # rouge : une réunion prévue se voit d'un coup d'œil (demande 31/10/2026)
COULEUR_REUNION_TENUE = "#22c55e"      # clôturée = verte, comme une tâche terminée


def _ajouter_reunions(events, start, end, filters):
    """Ajoute au calendrier les réunions Prévue/Tenue de la période. Si le calendrier est filtré sur un employé
    (custom_choix_du_staff), seules les réunions où il est participant apparaissent."""
    if not frappe.db.exists("DocType", "Reunion Activite"):
        return
    employe = None
    for f in filters or []:
        f = list(f)
        if len(f) >= 4 and f[-3] == "custom_choix_du_staff" and f[-2] in ("=", "like"):
            employe = str(f[-1]).strip("%")
    reunions = frappe.get_all("Reunion Activite", fields=["name", "titre", "date", "heure", "duree_min", "lieu", "lien_visio", "statut"],
                              filters={"statut": ["in", ["Prévue", "Tenue"]],
                                       "date": ["between", [str(frappe.utils.getdate(start)), str(frappe.utils.getdate(end))]]})
    if not reunions:
        return
    parts = {}
    for p in frappe.get_all("Reunion Participant", filters={"parent": ["in", [r.name for r in reunions]], "parenttype": "Reunion Activite"},
                            fields=["parent", "employe", "nom"], order_by="idx"):
        parts.setdefault(p.parent, []).append(p)
    # Qui voit quoi (19/10/2026) : un responsable du Suivi d'activité voit toutes les réunions ; un employé seulement
    # celles où il est participant — comme dans la page Suivi d'activité.
    from customization_app import suivi_activite as SA
    from customization_app.reunion_activite import etat_horaire
    moi = None if SA.est_responsable() else (SA.employe_de() or "")
    maintenant = frappe.utils.now_datetime()
    for r in reunions:
        mes = parts.get(r.name, [])
        participants = {p.employe for p in mes}
        if moi is not None and moi not in participants:
            continue
        if employe and employe not in participants:
            continue
        debut = frappe.utils.get_datetime("%s %s" % (r.date, frappe.utils.get_time(r.heure or "09:00:00")))
        fin = frappe.utils.add_to_date(debut, minutes=frappe.utils.cint(r.duree_min) or 45)
        terminee = etat_horaire(r, maintenant)["statut_affiche"] == "Terminée"
        events.append(frappe._dict({
            "doctype": "Reunion Activite", "name": r.name, "starts_on": debut, "ends_on": fin, "all_day": 0,
            "titre": "🗓️ %s%s" % (r.titre, " ✅" if terminee else ""),
            "color": COULEUR_REUNION_TENUE if terminee else COULEUR_REUNION,
            "status": "Completed" if terminee else "Open",
            "custom_employé": ", ".join(p.nom for p in mes), "custom_type_dintervention": "Réunion d'équipe",
            "subject": "%s%s" % (r.lieu or "", (" · " + r.lien_visio) if r.lien_visio else ""),
            "reunion": 1,
        }))


# Le colis Aramex se lit SUR LA TÂCHE (demande 01/09/2026) : quand la commande
# part par Aramex, la vignette du calendrier annonce le bordereau et le client,
# pour qu'on sache d'un coup d'œil ce qu'on doit remettre au transporteur.
ARAMEX_SANS_BORDEREAU = "//"


def _annoter_aramex(events):
    """Ajoute au titre des tâches Aramex la ligne « 📦 Aramex <code> · <client> ».

    ⚠️ ICI ET NON DANS LE TITRE ENREGISTRÉ. Le titre est composé à la sauvegarde
    par le Client Script de la fiche : y mettre le bordereau n'aurait rien changé
    aux 724 tâches déjà créées, et aurait figé une donnée qui bouge — le
    bordereau arrive APRÈS la tâche, avec le paiement. Calculé à l'affichage, il
    est juste au moment où on le lit.

    ⚠️ ET SANS TOUCHER À LA COULEUR : elle reste celle de l'employé
    (`compute_tache_color`), c'est elle qui fait lire le planning.

    Le bordereau manquant s'écrit « // » plutôt que de disparaître : une ligne
    Aramex sans numéro est une ANOMALIE à traiter, pas une tâche ordinaire.
    """
    from customization_app.traitement_commandes import aramex_des_commandes

    infos = aramex_des_commandes([e.get("commande_client") for e in events])
    if not infos:
        return
    for e in events:
        info = infos.get(e.get("commande_client"))
        if not info or not info["aramex"]:
            continue
        client = e.get("nom_client") or e.get("custom_client") or ""
        ligne = "📦 Aramex %s%s" % (info["bordereau"] or ARAMEX_SANS_BORDEREAU,
                                   (" · " + client) if client else "")
        # En DEUXIÈME ligne : la première porte le secteur ou « Annulé!!! » /
        # « terminé!!! », qui doit rester le premier mot lu.
        lignes = (e.get("titre") or "").split("\n")
        lignes.insert(1 if len(lignes) > 1 else len(lignes), ligne)
        e["titre"] = "\n".join(lignes)


# ---------------------------------------------------------------------------
# Bandeaux de la fiche Tache de travail — autres rendez-vous du client
# ---------------------------------------------------------------------------
def _datetime_rdv(valeur):
    """Datetime d'un champ de rendez-vous, ou None s'il est vide ou illisible."""
    if not valeur:
        return None
    if isinstance(valeur, datetime):
        return valeur
    try:
        return frappe.utils.get_datetime(valeur)
    except Exception:
        return None


def _libelle_rdv(rdv):
    """« Entretien avec Jamel le 03/09/2026 09:30 à 10:00 ».

    Chaque morceau manquant est simplement omis : un rendez-vous sans employé ou
    sans date reste ANNONCÉ, sinon on cache au technicien l'existence même du
    rendez-vous en conflit. C'est la concaténation naïve de ces champs facultatifs
    qui levait « can only concatenate str (not "NoneType") » à l'ouverture."""
    morceaux = [(rdv.get("custom_type_dintervention") or "").strip() or "Rendez-vous"]

    employe = (rdv.get("custom_employé") or "").strip()
    if employe:
        morceaux.append("avec " + employe)

    debut = _datetime_rdv(rdv.get("starts_on"))
    if debut:
        quand = "le " + debut.strftime("%d/%m/%Y %H:%M")
        fin = _datetime_rdv(rdv.get("ends_on"))
        if fin:
            quand += " à " + fin.strftime("%H:%M")
        morceaux.append(quand)

    return " ".join(morceaux)


def _creneaux_se_chevauchent(debut_a, fin_a, debut_b, fin_b):
    """Vrai si les deux créneaux se recouvrent. Deux créneaux qui se touchent
    (9h-10h puis 10h-11h) ne se chevauchent pas : c'est une journée normale.
    Un créneau sans fin est réduit à son instant de début — on ne crie pas au
    conflit sur une donnée qu'on n'a pas."""
    if not debut_a or not debut_b:
        return False
    fin_a = fin_a or debut_a
    fin_b = fin_b or debut_b
    return debut_a < fin_b and debut_b < fin_a


@frappe.whitelist()
def get_customer_booking_info(customer_name=None, task_name=None):
    """Les deux bandeaux affichés à l'ouverture d'une Tache de travail :
      - liste 0 (jaune) : les autres rendez-vous ouverts du client, à venir ;
      - liste 1 (rouge) : ceux qui chevauchent le créneau de la tâche ouverte.

    ⚠️ REMPLACE UN SERVER SCRIPT API DU MÊME NOM (en base). Celui-ci concaténait
    les champs du rendez-vous sans les protéger et levait « can only concatenate
    str (not "NoneType") » dès qu'un rendez-vous du client n'avait pas d'employé,
    de type ou de date — l'erreur s'affichait à chaque ouverture de la fiche.
    Le hook `override_whitelisted_methods` est consulté AVANT les Server Scripts
    (frappe/handler.py, execute_cmd) : le script en base est donc court-circuité
    sans qu'on touche aux fixtures.

    Le contrat du Client Script est conservé : `frappe.response["result"]` porte
    les deux listes de libellés."""
    ouverts = []
    conflits = []
    frappe.response["result"] = [ouverts, conflits]

    if not customer_name:
        return

    # ⚠️ LE DROIT SE VÉRIFIE AVANT TOUTE LECTURE, ET HORS DU FILET try/except.
    # La méthode est whitelistée : elle accepte n'importe quel n° de client venu
    # du navigateur. Sans ce contrôle, tout utilisateur connecté — même sans
    # accès aux tâches — obtiendrait les interventions, les techniciens et les
    # horaires d'un client en devinant son identifiant. Et le contrôle doit
    # rester hors du try : un refus de droit ne se transforme pas en bandeau vide.
    if not frappe.has_permission("Tache de travail", "read"):
        frappe.throw(_("Accès non autorisé aux rendez-vous"), frappe.PermissionError)
    # Une tâche PAS ENCORE ENREGISTRÉE porte un nom provisoire (« new-tache-de-travail-… ») : il n'y a rien à
    # protéger, et demander son droit de lecture faisait chercher un document inexistant — « Pas trouvé » dès que
    # l'on choisissait le client d'une nouvelle tâche (constaté le 18/11/2026, tout compte sauf Administrator).
    if task_name and not frappe.db.exists("Tache de travail", task_name):
        task_name = None
    if task_name and not frappe.has_permission("Tache de travail", "read", doc=task_name):
        frappe.throw(_("Accès non autorisé à la tâche {0}").format(task_name),
                     frappe.PermissionError)

    try:
        courante = {}
        if task_name:
            courante = frappe.db.get_value(
                "Tache de travail", task_name, ["starts_on", "ends_on"], as_dict=True
            ) or {}
        debut_courant = _datetime_rdv(courante.get("starts_on"))
        fin_courante = _datetime_rdv(courante.get("ends_on"))

        maintenant = frappe.utils.now_datetime()
        # `get_list` et NON `get_all` : la liste respecte les permissions de
        # l'appelant (rôles, permissions utilisateur, partages), comme le fait
        # déjà le calendrier (`get_custom_tache_events`). Le bandeau annonce donc
        # exactement les rendez-vous que cet utilisateur peut voir par ailleurs.
        rdvs = frappe.get_list(
            "Tache de travail",
            filters={
                "custom_client": customer_name,
                "status": ["not in", ["Completed", "Cancelled"]],
            },
            fields=["name", "custom_type_dintervention", "custom_employé",
                    "starts_on", "ends_on"],
            order_by="starts_on asc",
        )

        for rdv in rdvs:
            if task_name and rdv.get("name") == task_name:
                continue
            debut = _datetime_rdv(rdv.get("starts_on"))
            fin = _datetime_rdv(rdv.get("ends_on"))
            if _creneaux_se_chevauchent(debut_courant, fin_courante, debut, fin):
                conflits.append(_libelle_rdv(rdv))
            elif debut and debut >= maintenant:
                ouverts.append(_libelle_rdv(rdv))
    except frappe.PermissionError:
        raise
    except Exception:
        # Un bandeau d'information ne doit JAMAIS empêcher d'ouvrir la fiche.
        frappe.log_error(frappe.get_traceback(), "get_customer_booking_info")


@frappe.whitelist()
def get_data(data=None):
    return {
		"heatmap": True,
		"heatmap_message": _(
			"Ceci est basé sur les commandes client. Voir la chronologie ci-dessous pour plus de détails"
		),
		"fieldname": "customer",
		"non_standard_fieldnames": {
			"Payment Entry": "party",
			# Le client est porté par la table enfant « Journal Entry Account » :
			# Frappe sait compter et filtrer dessus (comme pour le tableau de bord
			# Article). C'est là que vivent les avoirs — créés comme utilisés.
			"Journal Entry": "party",
			"Quotation": "party_name",
			"Opportunity": "party_name",
			"Bank Account": "party",
			"Subscription": "party",
            "Appelle Client": "client",
            "Tache de travail":"custom_client",
		},
		"dynamic_links": {"party_name": ["Customer", "quotation_to"]},
		"transactions": [
			{"label": _("Pre Sales"), "items": ["Opportunity", "Quotation"]},
			{"label": _("Orders"), "items": ["Sales Order", "Delivery Note", "Sales Invoice"]},
			{"label": _("Payments"), "items": ["Payment Entry", "Journal Entry", "Bank Account", "Dunning"]},
			{
				"label": _("Support"),
				"items": ["Maintenance Schedule","Issue", "Maintenance Visit", "Installation Note", "Warranty Claim"],
			},
			{"label": _("Projects"), "items": ["Project"]},
			{"label": _("Pricing"), "items": ["Pricing Rule"]},
			{"label": _("Subscriptions"), "items": ["Subscription"]},
            {
                "label": _("Tache de travail"),
                "items": ["Tache de travail"]
            },
            # {
            #     "label": _("Liste Appelle Entretien"),
            #     "items": ["Appelle Client"]
            # },
		],
	}


def _compute_ar_hash(client, adresse, remarque, sujet=""):
    """SHA-256 court des 4 valeurs source pour détecter un changement."""
    raw = f"{client}|{adresse}|{remarque}|{sujet}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _translate_ar_fields(client, adresse, remarque, changed_fields, sujet=""):
    """
    Appelle OpenAI pour traduire en arabe tunisien uniquement les champs
    listés dans changed_fields ({'client', 'adresse', 'remarque', 'sujet'}).
    Retourne un dict avec seulement les clés des champs traduits.
    """
    if not changed_fields:
        return {}

    try:
        ai = frappe.get_single("AI Settings")
        api_key = ai.openai_api_key
        model   = ai.open_ai_model or "gpt-4o-mini"
    except Exception:
        return {}

    if not api_key:
        return {}

    # Construire la liste des items à traduire
    items_to_translate = []
    if "client" in changed_fields and client:
        items_to_translate.append(f'client: "{client}"')
    if "adresse" in changed_fields and adresse:
        items_to_translate.append(f'adresse: "{adresse}"')
    if "remarque" in changed_fields and remarque:
        items_to_translate.append(f'remarque: "{remarque}"')
    if "sujet" in changed_fields and sujet:
        items_to_translate.append(f'sujet: "{sujet}"')

    if not items_to_translate:
        return {}

    prompt = (
        "أنت مترجم محترف متخصص في الدارجة التونسية المكتوبة بالحروف العربية. "
        "ترجم القيم التالية إلى الدارجة التونسية بالحروف العربية فقط (لا روماني). "
        "أجب فقط بـ JSON صحيح يحتوي على نفس المفاتيح. "
        "ترجم أسماء الأشخاص إلى العربية كما تُنطق (مثال: Amal Hammouda → أمل حمودة). "
        "ترجم العناوين بشكل طبيعي (المدينة، الشارع، إلخ) بالحروف العربية. "
        "ترجم الرسائل والملاحظات للدارجة التونسية. "
        "IMPORTANT: garde tous les chiffres en numerals occidentaux (0-9), ne les convertis JAMAIS en chiffres arabes-indiens (٠١٢٣٤٥٦٧٨٩).\n\n"
        "القيم:\n" + "\n".join(items_to_translate)
    )

    try:
        import urllib.request
        payload = json.dumps({
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
        }).encode("utf-8")

        req = urllib.request.Request(
            "https://api.openai.com/v1/chat/completions",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        content = data["choices"][0]["message"]["content"]
        translated = json.loads(content)

        result = {}
        if "client" in translated:
            result["ar_client"]  = translated["client"]
        if "adresse" in translated:
            result["ar_adresse"] = translated["adresse"]
        if "remarque" in translated:
            result["ar_remarque"] = translated["remarque"]
        if "sujet" in translated:
            result["ar_sujet"] = translated["sujet"]
        return result

    except Exception as e:
        frappe.log_error(f"OpenAI translation error: {str(e)}", "translate_ar_fields")
        return {}


@frappe.whitelist()
def sync_interventions(doc_name, is_initial=False):
    lock_key = frappe.cache().make_key(f"sync_lock:{doc_name}")
    acquired = frappe.cache().set(lock_key, 1, nx=True, ex=60)
    if not acquired:
        rows_db = frappe.db.sql(
            "SELECT name, ar_client, ar_adresse, ar_remarque, ar_sujet "
            "FROM `tabIntervention` WHERE parent = %s",
            doc_name, as_dict=True
        )
        return {
            "added": 0, "removed": 0, "doc": doc_name, "locked": True,
            "ar_translations": {r.name: {
                "ar_client":   r.ar_client   or "",
                "ar_adresse":  r.ar_adresse  or "",
                "ar_remarque": r.ar_remarque or "",
                "ar_sujet":    r.ar_sujet    or "",
            } for r in rows_db}
        }
    try:
        return _sync_interventions_inner(doc_name, is_initial)
    finally:
        frappe.cache().delete(lock_key)


def _get_or_translate_task_ar(task_name, client, adresse, sujet):
    """
    Lit ar_* depuis Tache de travail.
    Si absents ou hash différent → traduit via OpenAI et stocke sur la tâche.
    Retourne (dict {ar_client, ar_adresse, ar_sujet}, new_hash).
    """
    new_hash = _compute_ar_hash(client, adresse, "", sujet)
    stored = frappe.db.get_value(
        "Tache de travail", task_name,
        ["ar_hash", "ar_client", "ar_adresse", "ar_sujet", "custom_type_dintervention"], as_dict=True
    ) or {}

    # Même règle qu’à l’enregistrement de la tâche pour la synchronisation du matin.
    if stored.pop("custom_type_dintervention", None) == "Prospection":
        return {}, new_hash
    if stored.get("ar_hash") == new_hash and stored.get("ar_client"):
        return stored, new_hash

    if not (client or adresse or sujet):
        return {}, new_hash

    changed = set()
    if client:  changed.add("client")
    if adresse: changed.add("adresse")
    if sujet:   changed.add("sujet")

    tr = _translate_ar_fields(client, adresse, "", changed, sujet)
    if tr:
        frappe.db.set_value("Tache de travail", task_name, {
            "ar_client":  tr.get("ar_client",  ""),
            "ar_adresse": tr.get("ar_adresse", ""),
            "ar_sujet":   tr.get("ar_sujet",   ""),
            "ar_hash":    new_hash,
        }, update_modified=False)
        return tr, new_hash

    return stored, new_hash


def _sync_interventions_inner(doc_name, is_initial=False):
    doc = frappe.get_doc("Mes Interventions Employe", doc_name)
    employee_daily = doc.get("employé") or doc.get("employee")
    doc_date = str(doc.date) if doc.date else frappe.utils.today()

    tasks = frappe.get_all(
        "Tache de travail",
        filters={
            "custom_choix_du_staff": employee_daily,
            "starts_on": ["between", [doc_date + " 00:00:00", doc_date + " 23:59:59"]],
            "status": ["!=", "Cancelled"]
        },
        fields=[
            "name", "custom_type_dintervention", "starts_on",
            "custom_client", "nom_client", "tel",
            "select_address", "details_adresse", "google_map",
            "rapport_visite", "subject", "commande_client",
        ],
        order_by="starts_on asc"
    )

    active_task_names = {t.name for t in tasks}
    task_map = {t.name: t for t in tasks}

    existing_rows = frappe.db.sql(
        "SELECT name, tache_de_travail, source_task, client, adresse, tel, heure, "
        "ar_client, ar_adresse, ar_sujet, ar_hash "
        "FROM `tabIntervention` WHERE parent = %s ORDER BY idx",
        doc_name, as_dict=True
    )
    source_to_row = {}
    for row in existing_rows:
        src = row.tache_de_travail or row.source_task
        if src:
            source_to_row[src] = row

    added = 0
    removed = 0
    updated = 0

    # ── 1. Supprimer les rows dont la tâche est annulée / supprimée ───────────
    for src in list(source_to_row.keys()):
        if src not in active_task_names:
            frappe.db.delete("Intervention", {"name": source_to_row[src].name})
            del source_to_row[src]
            removed += 1

    # ── 2. Rows existantes : détecter changement via hash ─────────────────────
    for src, row in source_to_row.items():
        task = task_map.get(src)
        if not task:
            continue

        client  = task.custom_client or task.nom_client or row.client or ""
        adresse = task.details_adresse or task.select_address or row.adresse or ""
        tel     = task.tel or ""
        heure   = str(task.starts_on) if task.starts_on else ""
        sujet   = task.subject or ""
        new_hash = _compute_ar_hash(client, adresse, "", sujet)

        # Détecter si les données de base ou les ar_* ont changé
        base_changed = (client != (row.client or "") or adresse != (row.adresse or "")
                        or tel != (row.tel or "") or heure != (row.heure or ""))

        if row.ar_hash == new_hash and row.ar_client and not base_changed:
            continue  # rien n'a changé

        # Distinguer "jamais traduit" (ar_hash vide) de "contenu modifié" (hash différent)
        is_content_changed = bool(row.ar_hash) and row.ar_hash != new_hash
        client_changed = client != (row.client or "")

        # Changement ou première traduction → (re)traduire sur la tâche + MAJ row
        task_ar, new_hash = _get_or_translate_task_ar(src, client, adresse, sujet)

        if client_changed:
            # Le client a changé → reset complet aux valeurs de la tâche
            frappe.db.set_value("Intervention", row.name, {
                "client":           client,
                "adresse":          adresse,
                "tel":              tel,
                "heure":            heure,
                "google_maps":      task.google_map or "",
                "remarque":         task.rapport_visite or "",
                "commande":         task.commande_client or "",
                "vente":            "",
                "photo1":           "",
                "photo2":           "",
                "photo3":           "",
                "nb_appels":        0,
                "nb_appels_detail": "",
                "annule":           0,
                "ar_client":        task_ar.get("ar_client",  ""),
                "ar_adresse":       task_ar.get("ar_adresse", ""),
                "ar_sujet":         task_ar.get("ar_sujet",   ""),
                "ar_hash":          new_hash if task_ar.get("ar_client") else "",
                "nouvelle_tache":   0 if is_initial else 1,
            }, update_modified=False)
        else:
            frappe.db.set_value("Intervention", row.name, {
                "client":         client,
                "adresse":        adresse,
                "tel":            tel,
                "heure":          heure,
                "ar_client":      task_ar.get("ar_client",  ""),
                "ar_adresse":     task_ar.get("ar_adresse", ""),
                "ar_sujet":       task_ar.get("ar_sujet",   ""),
                "ar_hash":        new_hash if task_ar.get("ar_client") else "",
                "nouvelle_tache": 0 if (is_initial or not is_content_changed) else 1,
            }, update_modified=False)
        updated += 1

    # ── 3. Nouvelles tâches → INSERT ──────────────────────────────────────────
    max_idx = frappe.db.sql(
        "SELECT COALESCE(MAX(idx), 0) FROM `tabIntervention` WHERE parent = %s",
        doc_name
    )[0][0] or 0

    now_dt = frappe.utils.now_datetime()
    user   = frappe.session.user or "Administrator"

    for task in tasks:
        if task.name in source_to_row:
            continue

        client   = task.custom_client or task.nom_client or ""
        adresse  = task.details_adresse or task.select_address or ""
        remarque = task.rapport_visite or ""
        sujet    = task.subject or ""

        task_ar, new_hash = _get_or_translate_task_ar(task.name, client, adresse, sujet)

        max_idx += 1
        frappe.db.sql("""
            INSERT INTO `tabIntervention`
                (name, parent, parenttype, parentfield, idx,
                 source_task, tache_de_travail, intervention, heure,
                 client, tel, adresse, google_maps, remarque, commande,
                 nouvelle_tache, ar_client, ar_adresse, ar_remarque, ar_sujet, ar_hash,
                 owner, creation, modified, modified_by, docstatus)
            VALUES
                (%s, %s, 'Mes Interventions Employe', 'tache', %s,
                 %s, %s, %s, %s,
                 %s, %s, %s, %s, %s, %s,
                 %s, %s, %s, %s, %s, %s,
                 %s, %s, %s, %s, 0)
        """, (
            frappe.generate_hash("", 10), doc_name, max_idx,
            task.name, task.name,
            task.custom_type_dintervention or "",
            task.starts_on or "",
            client, task.tel or "",
            adresse, task.google_map or "",
            remarque, task.commande_client or "",
            0 if is_initial else 1,
            task_ar.get("ar_client",  ""),
            task_ar.get("ar_adresse", ""),
            "",
            task_ar.get("ar_sujet",   ""),
            new_hash if task_ar.get("ar_client") else "",
            user, now_dt, now_dt, user,
        ))
        added += 1

    if added or removed or updated:
        frappe.db.commit()

    # Cron du matin → forcer nouvelle_tache=0 sur toutes les lignes
    if is_initial:
        frappe.db.sql(
            "UPDATE `tabIntervention` SET nouvelle_tache=0 WHERE parent=%s AND nouvelle_tache=1",
            doc_name
        )
        frappe.db.commit()

    db_rows = frappe.db.sql(
        "SELECT name, ar_client, ar_adresse, ar_remarque, ar_sujet "
        "FROM `tabIntervention` WHERE parent = %s",
        doc_name, as_dict=True
    )
    return {
        "added": added, "removed": removed, "doc": doc_name,
        "ar_translations": {r.name: {
            "ar_client":   r.ar_client   or "",
            "ar_adresse":  r.ar_adresse  or "",
            "ar_remarque": r.ar_remarque or "",
            "ar_sujet":    r.ar_sujet    or "",
        } for r in db_rows}
    }


@frappe.whitelist()
def test_cron_yesterday():
    """Lance tache_journalier_nizar sur hier pour tester."""
    import customization_app.api as api
    original_today = frappe.utils.today

    yesterday = frappe.utils.add_days(frappe.utils.today(), -1)
    frappe.utils.today = lambda: yesterday
    try:
        tache_journalier_nizar()
        return {"ran_for": yesterday}
    finally:
        frappe.utils.today = original_today


def sync_all_taches_to_interventions():
    """
    Cron (every minute) : pour toutes les Tache de travail actives du jour assignées à HR-EMP-00009,
    propager client, tel, adresse, heure + ar_* vers les rows tabIntervention correspondantes.
    """
    today = frappe.utils.today()
    EMPLOYEE = "HR-EMP-00009"

    tasks = frappe.db.sql("""
        SELECT name, custom_client, nom_client, tel, details_adresse, select_address,
               starts_on, subject, ar_client, ar_adresse, ar_sujet, ar_hash
        FROM `tabTache de travail`
        WHERE custom_choix_du_staff = %s
        AND DATE(starts_on) = %s
        AND status != 'Cancelled'
    """, (EMPLOYEE, today), as_dict=True)

    if not tasks:
        return

    updated = 0
    for task in tasks:
        client  = task.custom_client or task.nom_client or ""
        adresse = task.details_adresse or task.select_address or ""
        tel     = task.tel or ""
        heure   = str(task.starts_on) if task.starts_on else ""

        # Mettre à jour les données de base (client, tel, adresse, heure)
        frappe.db.sql("""
            UPDATE `tabIntervention`
            SET client  = %s,
                adresse = %s,
                tel     = %s,
                heure   = %s
            WHERE (tache_de_travail = %s OR source_task = %s)
        """, (client, adresse, tel, heure, task.name, task.name))

        # Mettre à jour les ar_* si la tâche a des traductions
        if task.ar_client and task.ar_hash:
            frappe.db.sql("""
                UPDATE `tabIntervention`
                SET ar_client  = %s,
                    ar_adresse = %s,
                    ar_sujet   = %s,
                    ar_hash    = %s
                WHERE (tache_de_travail = %s OR source_task = %s)
                AND (ar_hash != %s OR ar_hash IS NULL OR ar_hash = '')
            """, (
                task.ar_client, task.ar_adresse or "", task.ar_sujet or "", task.ar_hash,
                task.name, task.name, task.ar_hash,
            ))

        updated += 1

    if updated:
        frappe.db.commit()


def tache_journalier_nizar():
    """
    Scheduled job (30 7 * * *) — uniquement pour HR-EMP-00009 :
    1. Récupère toutes les Tache de travail actives du jour
    2. Traduit en arabe celles qui ne le sont pas encore (stockage sur la tâche)
    3. Crée le doc Mes Interventions Employe du jour si inexistant
    4. Sync des rows (is_initial=True → nouvelle_tache=0 sur tout)
    5. Crée la tâche vérification stock si besoin
    """
    today     = frappe.utils.today()
    yesterday = frappe.utils.add_days(today, -1)

    EMPLOYEE_DAILY = "HR-EMP-00009"
    EMPLOYEE_STOCK = "HR-EMP-00001"

    # ── 1. Récupérer les tâches du jour pour cet employé ──────────────────────
    tasks_today = frappe.get_all(
        "Tache de travail",
        filters={
            "custom_choix_du_staff": EMPLOYEE_DAILY,
            "starts_on": ["between", [today + " 00:00:00", today + " 23:59:59"]],
            "status": ["!=", "Cancelled"]
        },
        fields=[
            "name", "custom_client", "nom_client",
            "select_address", "details_adresse", "subject",
        ]
    )

    if not tasks_today:
        return

    # ── 2. Traduire toutes les tâches AVANT de créer le doc ───────────────────
    # Logique de traduction centralisée sur Tache de travail :
    # si ar_* manquants ou hash différent → OpenAI + stockage sur la tâche
    for task in tasks_today:
        client  = task.custom_client or task.nom_client or ""
        adresse = task.details_adresse or task.select_address or ""
        sujet   = task.subject or ""
        _get_or_translate_task_ar(task.name, client, adresse, sujet)

    frappe.db.commit()

    # ── 3. Créer le doc du jour si inexistant ─────────────────────────────────
    doc_name = frappe.db.exists("Mes Interventions Employe", {
        "employé": EMPLOYEE_DAILY,
        "date": today
    })

    if not doc_name:
        employee_full_name = frappe.db.get_value("Employee", EMPLOYEE_DAILY, "employee_name") or EMPLOYEE_DAILY
        doc_name = f"{employee_full_name} - {frappe.utils.formatdate(today, 'dd-MM-yyyy')}"
        frappe.get_doc({
            "doctype": "Mes Interventions Employe",
            "name": doc_name,
            "employé": EMPLOYEE_DAILY,
            "date": today
        }).insert(ignore_permissions=True)
        frappe.db.commit()

    # ── 4. Sync des rows — is_initial=True → pas de badge جديد le matin ───────
    sync_interventions(doc_name, is_initial=True)

    # ── 5. Créer tâche vérification stock si interventions hier ───────────────
    taches_hier = frappe.get_all(
        "Tache de travail",
        filters={
            "custom_choix_du_staff": EMPLOYEE_DAILY,
            "starts_on": ["between", [yesterday + " 00:00:00", yesterday + " 23:59:59"]],
            "status": ["!=", "Cancelled"]
        },
        fields=["name"],
        limit_page_length=1
    )

    if taches_hier:
        stock_task_exists = frappe.db.exists("Tache de travail", {
            "custom_choix_du_staff": EMPLOYEE_STOCK,
            "starts_on": today + " 08:45:00",
            "titre": "Vérification Stock nizar"
        })
        if not stock_task_exists:
            frappe.get_doc({
                "doctype":                   "Tache de travail",
                "custom_choix_du_staff":     EMPLOYEE_STOCK,
                "custom_type_dintervention": "Autre",
                "titre":                     "Vérification Stock nizar",
                "starts_on":                 today + " 08:45:00",
                "ends_on":                   today + " 09:45:00",    # une heure à partir de 8 h 45 (20/11/2026)
                "subject":                   "Vérification Stock nizar",
            }).insert(ignore_permissions=True)
            frappe.db.commit()


# ─── Helpers for on_submit_mes_interventions ─────────────────────────────────

def _attach_file_to_doc(file_url, doctype, docname):
    """Create a File attachment record linking an existing file to a doctype."""
    if not file_url:
        return
    # Skip if already attached
    if frappe.db.exists("File", {
        "file_url": file_url,
        "attached_to_doctype": doctype,
        "attached_to_name": docname,
    }):
        return
    orig = frappe.db.get_value(
        "File", {"file_url": file_url}, ["file_name", "is_private"], as_dict=True
    )
    file_name = (orig.file_name if orig else None) or file_url.split("/")[-1]
    is_private = orig.is_private if orig else 0
    frappe.get_doc({
        "doctype": "File",
        "file_url": file_url,
        "file_name": file_name,
        "attached_to_doctype": doctype,
        "attached_to_name": docname,
        "is_private": is_private,
    }).insert(ignore_permissions=True)


def _cancel_or_delete_so(so_name):
    """Cancel/delete a Sales Order and any related Delivery Notes, ignoring link constraints."""
    if not frappe.db.exists("Sales Order", so_name):
        return

    # 1. Cancel/delete related Delivery Notes first
    dn_names = frappe.get_all(
        "Delivery Note Item",
        filters={"against_sales_order": so_name, "docstatus": ["!=", 2]},
        fields=["distinct parent"],
        as_list=True,
    )
    for (dn_name,) in dn_names:
        dn = frappe.get_doc("Delivery Note", dn_name)
        if dn.docstatus == 1:
            dn.flags.ignore_permissions = True
            dn.flags.ignore_links = True
            dn.cancel()
        frappe.delete_doc("Delivery Note", dn_name, force=True, ignore_permissions=True, ignore_on_trash=True)

    # 2. Cancel/delete the Sales Order
    so = frappe.get_doc("Sales Order", so_name)
    if so.docstatus == 1:
        so.flags.ignore_permissions = True
        so.flags.ignore_links = True
        so.cancel()
    # Les échéanciers que l'annulation vient d'ANNULER (26/11/2026 : plus supprimés) citent encore la commande : la référence
    # est retirée et la commande nommée dans un commentaire, sinon ils pointeraient vers une commande disparue.
    from customization_app.annulation_commande import _delier_echeanciers_annules
    _delier_echeanciers_annules(so)
    frappe.delete_doc("Sales Order", so_name, force=True, ignore_permissions=True, ignore_on_trash=True)


def _create_so_from_pos(pos_name, extra_items=None):
    """
    Create a draft Sales Order from a POS Invoice.
    - Items from POS Invoice keep their POS warehouse.
    - extra_items (list of dicts) are appended with their original warehouse.
    - Payment schedule is built exclusively from POS payments.
    """
    pos = frappe.get_doc("POS Invoice", pos_name)

    so = frappe.new_doc("Sales Order")
    so.customer = pos.customer
    so.transaction_date = pos.posting_date
    so.delivery_date = pos.posting_date
    so.order_type = "Sales"
    so.company = pos.company
    so.currency = pos.currency or "TND"
    so.selling_price_list = pos.selling_price_list or "Vente standard"
    so.ignore_pricing_rule = 1
    so.custom_type_de_transaction = "Vente directe sans BL et Facture"
    so.taxes_and_charges = "Vente Standard Sans Timbre Fiscale - A&S"

    # Populate taxes rows from the template
    taxes_template = frappe.get_doc("Sales Taxes and Charges Template", "Vente Standard Sans Timbre Fiscale - A&S")
    for tax in taxes_template.taxes:
        so.append("taxes", {
            "charge_type":        tax.charge_type,
            "account_head":       tax.account_head,
            "description":        tax.description or "",
            "rate":               tax.rate,
            "included_in_print_rate": tax.included_in_print_rate,
        })

    # Items from POS Invoice — warehouse = POS store warehouse
    for item in pos.items:
        so.append("items", {
            "item_code":   item.item_code,
            "item_name":   item.item_name,
            "description": item.description or "",
            "qty":         item.qty,
            "rate":        item.rate,
            "warehouse":   item.warehouse,
            "delivery_date": pos.posting_date,
            "uom":         item.uom,
            "stock_uom":   item.stock_uom,
        })

    # Extra items from an old Sales Order — respect their original warehouse
    if extra_items:
        for item in extra_items:
            so.append("items", {
                "item_code":   item["item_code"],
                "item_name":   item.get("item_name", ""),
                "description": item.get("description", ""),
                "qty":         item["qty"],
                "rate":        item["rate"],
                "warehouse":   item["warehouse"],
                "delivery_date": pos.posting_date,
                "uom":         item.get("uom", "Nos"),
                "stock_uom":   item.get("stock_uom", "Nos"),
            })

    # ── Payment schedule from POS payments ──
    # Collect non-zero POS payments
    pos_payments = [(float(p.amount or 0), p.mode_of_payment)
                    for p in pos.payments if float(p.amount or 0) > 0]
    total_payments = sum(a for a, _ in pos_payments)

    if pos_payments and total_payments > 0:
        for idx, (amt, mop) in enumerate(pos_payments):
            is_last = (idx == len(pos_payments) - 1)
            portion = round(amt / total_payments * 100, 6) if not is_last else None
            # Each row must have a unique due_date — increment by idx days
            due = frappe.utils.add_days(frappe.utils.getdate(pos.posting_date), idx)
            so.append("payment_schedule", {
                "due_date":        due,
                "payment_amount":  amt,
                "mode_of_payment": mop,
                "invoice_portion": portion,
            })
        # Force last row's portion to be whatever makes the sum exactly 100
        if so.payment_schedule:
            total_so_far = sum(r.invoice_portion or 0 for r in so.payment_schedule[:-1])
            so.payment_schedule[-1].invoice_portion = round(100 - total_so_far, 6)

    so.flags.ignore_permissions = True
    so.flags.ignore_mandatory = True
    so.insert(ignore_permissions=True)
    return so


@frappe.whitelist()
def get_historique_taches_client(client, exclude=None, limit=25):
    """Historique des Tâches de travail d'un client (date, type d'intervention,
    statut, rapport d'intervention) — affiché sur le formulaire Tâche de travail
    dès la sélection du client, avant même l'insertion.
    Volontairement SANS restriction de permissions (comme search_customer_all) :
    tout utilisateur qui crée une tâche voit l'historique complet du client,
    y compris les tâches non partagées avec lui."""
    if not client:
        return []
    filters = {"custom_client": client}
    if exclude:
        filters["name"] = ("!=", exclude)
    return frappe.get_all(
        "Tache de travail",
        filters=filters,
        fields=["name", "starts_on", "custom_type_dintervention", "status",
                "rapport_visite", "custom_employé", "subject"],
        order_by="starts_on desc",
        limit_page_length=int(limit or 25),
    )


# Durée d'une intervention, en MINUTES. C'est LA référence : les tables JavaScript
# (`calendrier_rdv_button.js` et le Client Script « Calender View Tache de travail ») ne servent
# qu'à pré-remplir l'écran, celle-ci tranche.
DUREE_INTERVENTION = {
    "Entretien": 30,
    "Installation": 75,
    "Réparation": 75,       # 1 h 15 partout : création, portail /rdv, tournées, atelier (décision 05/10/2026)
    "Livraison": 30,
    "Visite": 120,
    "Autre": 120,
    "Prospection": 60,
}
DUREE_DEFAUT = 120


def _fixer_duree_a_la_creation(doc):
    """À la CRÉATION, c'est le type d'intervention qui fixe la fin — jamais le calendrier.

    ⚠️ POURQUOI CÔTÉ SERVEUR. La durée était calculée en JavaScript, et elle ne s'appliquait
    jamais : le calendrier renvoie l'heure de fin du créneau CLIQUÉ (le pas de la grille,
    30 min), `ends_on` arrivait donc déjà rempli et le calcul par type était sauté. Toutes les
    interventions duraient 30 minutes, installation comprise. Corriger le JavaScript ne suffit
    pas — le fichier reste dans le cache du navigateur jusqu'à 12 h, et le suffixe de version
    n'est recalculé qu'au redémarrage du worker. Une règle métier ne peut pas dépendre de l'âge
    d'un onglet ouvert.

    ⚠️ SEULEMENT À LA CRÉATION. Redimensionner un rendez-vous au calendrier, ou corriger sa fin
    à la main, sont des gestes délibérés : ils passent par une mise à jour, et on n'y touche pas.
    """
    # 08/12/2026 : d'abord la durée de la MACHINE (osmoseur domestique, commercial 20", adoucisseur…) — à la création,
    # et de nouveau quand la commande, le client ou le type change tant que la durée n'a pas été retouchée.
    from customization_app import duree_tache
    if duree_tache.poser(doc):
        return
    if not doc.get("__islocal") or not doc.get("starts_on"):
        return
    # Une tâche créée par le code avec une durée VOULUE (vérification de stock : la durée du réglage)
    # la garde — le type ne décide que pour les saisies à la main et au calendrier.
    if doc.flags.get("duree_fixee"):
        return
    minutes = DUREE_INTERVENTION.get(doc.get("custom_type_dintervention"), DUREE_DEFAUT)
    doc.ends_on = frappe.utils.add_to_date(frappe.utils.get_datetime(doc.starts_on),
                                           minutes=minutes)
    # Durée du type, posée ici aussi : la commande liée plus tard pourra la remplacer par celle de sa machine.
    if frappe.get_meta(doc.doctype).has_field(duree_tache.CHAMP_AUTO) and doc.get("custom_type_dintervention") in duree_tache.SERVICES:
        doc.set(duree_tache.CHAMP_AUTO, minutes)


def before_save_tache_de_travail(doc, method=None):
    """Set color (source unique) + traduire en arabe si client/adresse/sujet ont changé."""
    # Tournée commerciale : la clôture exige une tournée complète (visites avec
    # photo + GPS + compte rendu). Bloque le passage à Completed sinon.
    from customization_app.tournee import check_cloture_tournee
    check_cloture_tournee(doc)

    # Photos obligatoires à la clôture (Entretien/Installation/Réparation/Livraison),
    # dispense par code superviseur — règle serveur, voir cloture_tache.py.
    from customization_app.cloture_tache import verifier_photos_cloture
    verifier_photos_cloture(doc)

    _fixer_duree_a_la_creation(doc)

    # « En renfort » (08/12/2026) : ni congé, ni le chef, ni doublon, ni employé parti ; l'équipe changée est notée
    # sur la tâche. ⚠️ Ici et non dans le contrôleur : « Tache de travail » est un DocType personnalisé
    # (custom = 1), Frappe n'en charge jamais le fichier Python.
    from customization_app import renfort
    renfort.valider(doc)
    renfort.tracer(doc)

    # Jour férié : on prévient, on ne bloque pas (19/10/2026).
    from customization_app.jours_feries import avertir_ferie
    avertir_ferie(doc)

    # Technicien absent ce jour-là, ou déjà pris à cette heure : on prévient, on ne bloque pas (12/12/2026). Le
    # portail ne pose jamais ces cas ; ils naissent au calendrier, au glisser, dans « Gérer les interventions ».
    from customization_app.rdv_garde_fous import avertir as avertir_conflits_rdv
    avertir_conflits_rdv(doc)

    # Le nom de l'employé affiché suit TOUJOURS le choix du staff (voir tache_employe.py).
    from customization_app.tache_employe import aligner_nom_employe
    aligner_nom_employe(doc)

    # Couleur : seule autorité. Priorité statut > partenaire > prospection > staff > défaut.
    doc.color = compute_tache_color(doc)

    # Titre du calendrier : composé par le formulaire (Client Script « Calender View Tache de travail »), donc VIDE
    # pour toute tâche créée par le serveur — tournée commerciale du tableau Clients B2B, tâche de relance de Ma
    # Tournée, API… Le calendrier affiche `titre`, pas `subject` : ces tâches y apparaissaient comme un bloc sans
    # texte (constaté par l'utilisateur le 04/11/2026). Même règle que le formulaire, jamais par-dessus un titre posé.
    if doc.get("custom_type_dintervention") == "Prospection" or not (doc.get("titre") or "").strip():
        doc.titre = composer_titre(doc)

    # Détail adresse : garde-fou de dernier recours. Le champ est un Data (140),
    # et plusieurs composeurs d'adresse vivent hors de ce dépôt (Client Scripts en
    # base). Plutôt que de laisser l'enregistrement échouer sur « Valeur trop
    # grande » — et de perdre le rendez-vous que l'on vient de prendre — on
    # compacte ici, quel que soit le chemin de création.
    doc.details_adresse = compacter_details_adresse(doc.get("details_adresse"))

    # Lien Google Map : toujours synchronisé depuis l'adresse affectée,
    # indépendamment de l'utilisateur et du chemin de création (bouton RDV,
    # liste d'appel, rattrapage, formulaire...). N'écrase pas si l'adresse n'a pas de lien.
    # ⚠️ SEULEMENT SI LE CHAMP EST VIDE. Le bouton « 📍 Ma position » de la fiche
    # écrit la position GPS réelle du technicien dans google_map ; écraser
    # systématiquement depuis l'adresse effaçait cette valeur à chaque save.
    # Changer d'adresse vide d'abord le champ (clear_address_fields côté client),
    # la synchro le re-remplit donc bien dans ce cas.
    gmap = _address_google_map(doc.get("select_address"))
    if gmap and not doc.get("google_map"):
        doc.google_map = gmap

    # ... et le RETOUR : la position relevée à la clôture est reportée sur
    # l'adresse quand celle-ci n'a pas encore de lien, pour que la PROCHAINE
    # intervention à la même adresse naisse déjà localisée (voir cloture_tache).
    # Ici plutôt que dans le dialogue de clôture : tous les chemins de clôture
    # (fiche, dialogue, partenaire, Mes Interventions Employe) finissent par un
    # save de la tâche.
    from customization_app.cloture_tache import propager_google_map_vers_adresse
    propager_google_map_vers_adresse(doc)

    # Téléphone : toujours synchronisé depuis le client (custom_liste_telephone),
    # quelle que soit la source de création. N'écrase pas si le client n'a pas de numéro.
    phone = _customer_phone(doc.get("custom_client"))
    if phone:
        doc.tel = phone

    # Une liste d’appels au magasin ne part pas au service de traduction.
    if doc.get("custom_type_dintervention") == "Prospection":
        return
    EMPLOYEE = "HR-EMP-00009"
    if doc.custom_choix_du_staff != EMPLOYEE:
        return

    client  = doc.custom_client or doc.nom_client or ""
    adresse = doc.details_adresse or doc.select_address or ""
    sujet   = doc.subject or ""

    if not (client or adresse or sujet):
        return

    new_hash = _compute_ar_hash(client, adresse, "", sujet)

    # Lire le hash stocké en DB (doc.ar_hash est None lors de la création)
    stored_hash = frappe.db.get_value("Tache de travail", doc.name, "ar_hash") or ""

    if stored_hash == new_hash and doc.get("ar_client"):
        return  # rien n'a changé

    changed = set()
    hash_changed = stored_hash != new_hash
    if client  and (hash_changed or not doc.get("ar_client")):  changed.add("client")
    if adresse and (hash_changed or not doc.get("ar_adresse")): changed.add("adresse")
    if sujet   and (hash_changed or not doc.get("ar_sujet")):   changed.add("sujet")

    if not changed:
        return

    try:
        translations = _translate_ar_fields(client, adresse, "", changed, sujet)
    except Exception as e:
        frappe.log_error(frappe.get_traceback(), "before_save_tache_de_travail")
        frappe.throw(f"Erreur traduction arabe : {e}")

    if translations:
        # Écrire directement sur doc — sauvegardé avec le reste du document
        doc.ar_client  = translations.get("ar_client",  "")
        doc.ar_adresse = translations.get("ar_adresse", "")
        doc.ar_sujet   = translations.get("ar_sujet",   "")
        doc.ar_hash    = new_hash
        # Mémoriser pour propager après save
        doc._ar_translations_to_propagate = (translations, new_hash)
    else:
        frappe.msgprint(
            "⚠️ Traduction arabe échouée — vérifiez les paramètres OpenAI (AI Settings).",
            alert=True, indicator="orange"
        )


def after_save_tache_de_travail(doc, method=None):
    """Propager toutes les données (ar_* + client/adresse/tel) aux lignes Intervention après save."""
    try:
        client  = doc.custom_client or doc.nom_client or ""
        adresse = doc.details_adresse or doc.select_address or ""
        tel     = doc.tel or ""
        heure   = str(doc.starts_on) if doc.starts_on else ""

        # Toujours mettre à jour client/adresse/tel/heure (changements sans traduction)
        frappe.db.sql("""
            UPDATE `tabIntervention`
            SET client  = %s,
                adresse = %s,
                tel     = %s,
                heure   = %s
            WHERE (tache_de_travail = %s OR source_task = %s)
        """, (client, adresse, tel, heure, doc.name, doc.name))

        # Propager les traductions ar_* si elles ont été recalculées
        data = getattr(doc, "_ar_translations_to_propagate", None)
        if data:
            translations, new_hash = data
            frappe.db.sql("""
                UPDATE `tabIntervention`
                SET ar_client      = %s,
                    ar_adresse     = %s,
                    ar_sujet       = %s,
                    ar_hash        = %s,
                    nouvelle_tache = 1
                WHERE (tache_de_travail = %s OR source_task = %s)
                AND   ar_hash != %s
            """, (
                translations.get("ar_client",  ""),
                translations.get("ar_adresse", ""),
                translations.get("ar_sujet",   ""),
                new_hash,
                doc.name, doc.name,
                new_hash,
            ))

        frappe.db.commit()
    except Exception:
        frappe.log_error(frappe.get_traceback(), "after_save_tache_de_travail")


def _annuler_tache_et_commande(tache_name, so_name):
    """
    Annule la Tache de travail, sa commande (Sales Order) et le bon de livraison
    lié, en ignorant les contraintes de liens.
    """
    # 1. Annuler le bon de livraison lié à la commande
    if so_name and frappe.db.exists("Sales Order", so_name):
        dn_names = frappe.get_all(
            "Delivery Note Item",
            filters={"against_sales_order": so_name, "docstatus": ["!=", 2]},
            fields=["distinct parent"],
            as_list=True,
        )
        for (dn_name,) in dn_names:
            try:
                dn = frappe.get_doc("Delivery Note", dn_name)
                if dn.docstatus == 1:
                    dn.flags.ignore_permissions = True
                    dn.flags.ignore_links = True
                    dn.cancel()
            except Exception as e:
                frappe.log_error(f"Annulation BL {dn_name}: {str(e)}", "annuler_tache")

        # 2. Annuler la commande
        try:
            so = frappe.get_doc("Sales Order", so_name)
            if so.docstatus == 1:
                so.flags.ignore_permissions = True
                so.flags.ignore_links = True
                so.cancel()
        except Exception as e:
            frappe.log_error(f"Annulation SO {so_name}: {str(e)}", "annuler_tache")

    # 3. Annuler la Tache de travail
    if tache_name and frappe.db.exists("Tache de travail", tache_name):
        try:
            frappe.db.set_value("Tache de travail", tache_name, "status", "Cancelled")
        except Exception as e:
            frappe.log_error(f"Annulation tache {tache_name}: {str(e)}", "annuler_tache")


def before_submit_mes_interventions(doc, method=None):
    """
    Triggered automatically on submit of Mes Interventions Employe.
    For each intervention row:
      0. Si annule=1 → annule tache + commande + BL, skip le reste.
      1. Attaches photo1/photo2/photo3 to the Tache de travail.
      2. Updates google_map on the Tache de travail if not already set.
      3. Sales Order logic:
         - vente only (no commande)  → create SO from POS, link to task
         - commande only (no vente)  → do nothing
         - both vente + commande     → cancel old SO, create new from POS + old SO
      4. If task has commande + all 3 photos + google maps → set status = Completed.
    """
    results = {"created": 0, "updated": 0, "errors": []}

    for row in doc.tache:
        if not row.tache_de_travail:
            continue

        try:
            task = frappe.get_doc("Tache de travail", row.tache_de_travail)
        except Exception as e:
            results["errors"].append(f"Tâche introuvable {row.tache_de_travail}: {str(e)}")
            continue

        # 0. Si la ligne est annulée → annule tache + commande + BL et passe à la suivante
        if row.annule:
            so_to_cancel = row.commande or task.get("commande_client") or ""
            _annuler_tache_et_commande(row.tache_de_travail, so_to_cancel)
            continue

        task_changed = False

        # 1. Attach photos to Tache de travail + store URLs in liste_photos fields
        for photo_field in ["photo1", "photo2", "photo3"]:
            url = row.get(photo_field)
            if url:
                try:
                    _attach_file_to_doc(url, "Tache de travail", task.name)
                except Exception as e:
                    results["errors"].append(f"Photo {photo_field} → {task.name}: {str(e)}")

        # photo1 + photo2 → liste_photos_avant (newline-separated)
        avant_urls = [row.get(f) for f in ["photo1", "photo2"] if row.get(f)]
        if avant_urls:
            existing = task.get("liste_photos_avant") or ""
            existing_list = [u.strip() for u in existing.splitlines() if u.strip()]
            for u in avant_urls:
                if u not in existing_list:
                    existing_list.append(u)
            task.liste_photos_avant = "\n".join(existing_list)
            task_changed = True

        # photo3 → liste_photos_apres
        apres_url = row.get("photo3")
        if apres_url:
            existing = task.get("liste_photos_apres") or ""
            existing_list = [u.strip() for u in existing.splitlines() if u.strip()]
            if apres_url not in existing_list:
                existing_list.append(apres_url)
            task.liste_photos_apres = "\n".join(existing_list)
            task_changed = True

        # 2. Update google_map on Tache de travail if not already set
        if row.google_maps and not task.google_map:
            task.google_map = row.google_maps
            task_changed = True

        # 3. Sales Order logic
        has_vente    = bool(row.vente    and str(row.vente).strip())
        has_commande = bool(row.commande and str(row.commande).strip())

        if has_vente and not has_commande:
            try:
                so = _create_so_from_pos(row.vente)
                row.commande = so.name
                task.commande_client = so.name
                task_changed = True
                results["created"] += 1
            except Exception as e:
                results["errors"].append(f"Création commande depuis {row.vente}: {str(e)}")

        elif has_vente and has_commande:
            try:
                old_so = frappe.get_doc("Sales Order", row.commande)
                old_items = [
                    {
                        "item_code":   i.item_code,
                        "item_name":   i.item_name,
                        "description": i.description or "",
                        "qty":         i.qty,
                        "rate":        i.rate,
                        "warehouse":   i.warehouse,
                        "delivery_date": None,
                        "uom":         i.uom,
                        "stock_uom":   i.stock_uom,
                    }
                    for i in old_so.items
                ]
                _cancel_or_delete_so(row.commande)
                so = _create_so_from_pos(row.vente, extra_items=old_items)
                row.commande = so.name
                task.commande_client = so.name
                task_changed = True
                results["updated"] += 1
            except Exception as e:
                results["errors"].append(f"Màj commande {row.commande}: {str(e)}")

        # 4. Set status Completed if all conditions met
        has_all_photos = bool(row.photo1 and row.photo2 and row.photo3)
        has_maps       = bool(row.google_maps and str(row.google_maps).strip())
        has_cmd        = bool(row.commande and str(row.commande).strip())

        if has_all_photos and has_maps and has_cmd:
            task.status = "Completed"
            task_changed = True

        if task_changed:
            task.save(ignore_permissions=True)

    # Doc is still in draft — child row changes will be persisted by the submit transaction
    # No need for db.set_value; just modify the row objects directly.

    if results["errors"]:
        frappe.log_error(
            "\n".join(results["errors"]),
            "before_submit_mes_interventions errors"
        )
    return results


@frappe.whitelist()
def delete_doc_nizar_today():
    """Supprime le doc Nizar du jour pour pouvoir le recréer proprement."""
    today = frappe.utils.today()
    rows = frappe.db.sql(
        "SELECT name FROM `tabMes Interventions Employe` WHERE `employé`='HR-EMP-00009' AND date=%s",
        (today,), as_dict=True
    )
    deleted = []
    for r in rows:
        frappe.delete_doc("Mes Interventions Employe", r.name, force=True, ignore_permissions=True)
        deleted.append(r.name)
    frappe.db.commit()
    return {"deleted": deleted}


@frappe.whitelist()
def count_tasks_today():
    """Compte les tâches de Nizar pour aujourd'hui."""
    today = frappe.utils.today()
    count = frappe.db.sql(
        "SELECT COUNT(*) as nb FROM `tabTache de travail` WHERE custom_choix_du_staff='HR-EMP-00009' AND starts_on BETWEEN %(a)s AND %(b)s AND status != 'Cancelled'",
        {"a": today + " 00:00:00", "b": today + " 23:59:59"},
        as_dict=True
    )
    return {"today": today, "count": count[0]["nb"] if count else 0}


@frappe.whitelist()
def check_first_ar():
    """Vérifie les 3 premières lignes traduites en DB."""
    rows = frappe.db.sql(
        "SELECT name, client, ar_client, ar_adresse, ar_hash FROM `tabIntervention` WHERE ar_hash IS NOT NULL LIMIT 3",
        as_dict=True
    )
    return rows


@frappe.whitelist()
def list_docs_nizar():
    """Liste les docs Mes Interventions Employe pour Nizar."""
    rows = frappe.db.sql(
        "SELECT name, date FROM `tabMes Interventions Employe` WHERE `employé`='HR-EMP-00009' ORDER BY date DESC LIMIT 5",
        as_dict=True
    )
    return rows


@frappe.whitelist()
def debug_sync(doc_name):
    """Appelle sync_interventions et retourne un aperçu des ar_translations."""
    result = sync_interventions(doc_name)
    ar = result.get("ar_translations", {})
    # Retourner seulement les 3 premières entrées pour lisibilité
    sample = dict(list(ar.items())[:3])
    return {"total_rows": len(ar), "sample": sample, "added": result.get("added"), "removed": result.get("removed")}


@frappe.whitelist()
def reset_ar_cache():
    """Réinitialise le cache de traduction arabe pour forcer une re-traduction."""
    frappe.db.sql("UPDATE `tabIntervention` SET ar_hash=NULL, ar_client=NULL, ar_adresse=NULL, ar_remarque=NULL, ar_sujet=NULL")
    frappe.db.commit()
    return {"reset": True}


@frappe.whitelist()
def test_translation():
    """Test direct de la traduction OpenAI — retourne le résultat ou l'erreur."""
    try:
        result = _translate_ar_fields(
            client="Amal Hammouda",
            adresse="El Nasr 2, Ariana, Tunisia",
            remarque="test",
            changed_fields={"client", "adresse", "remarque"},
            sujet="صيانة"
        )
        return {"ok": True, "result": result}
    except Exception as e:
        import traceback
        return {"ok": False, "error": str(e), "traceback": traceback.format_exc()}


@frappe.whitelist()
def force_translate_nizar():
    """Force la traduction de toutes les lignes des docs récents de Nizar."""
    docs = frappe.db.sql(
        "SELECT name FROM `tabMes Interventions Employe` WHERE `employé`='HR-EMP-00009' ORDER BY date DESC LIMIT 3",
        as_dict=True
    )
    total = 0
    for d in docs:
        result = force_translate_doc(d.name)
        total += result.get("translated", 0)
    return {"docs_processed": len(docs), "total_translated": total}


@frappe.whitelist()
def force_translate_doc(doc_name):
    """Force la traduction de toutes les lignes d'un doc (bench execute)."""
    doc = frappe.get_doc("Mes Interventions Employe", doc_name)
    translated_count = 0
    errors = []
    for row in doc.tache:
        source = row.tache_de_travail or row.source_task
        if not source:
            continue
        task = frappe.db.get_value("Tache de travail", source, [
            "custom_client", "nom_client", "details_adresse", "select_address",
            "rapport_visite", "subject"
        ], as_dict=True) or {}
        client   = task.get("custom_client") or task.get("nom_client") or row.client or ""
        adresse  = task.get("details_adresse") or task.get("select_address") or row.adresse or ""
        remarque = task.get("rapport_visite") or row.remarque or ""
        sujet    = task.get("subject") or ""
        if not client and not adresse:
            continue
        changed = set()
        if client:   changed.add("client")
        if adresse:  changed.add("adresse")
        if remarque: changed.add("remarque")
        if sujet:    changed.add("sujet")
        try:
            translations = _translate_ar_fields(client, adresse, remarque, changed, sujet)
            if translations and row.name:
                new_hash = _compute_ar_hash(client, adresse, remarque, sujet)
                frappe.db.set_value("Intervention", row.name, {
                    "ar_client":   translations.get("ar_client", ""),
                    "ar_adresse":  translations.get("ar_adresse", ""),
                    "ar_remarque": translations.get("ar_remarque", ""),
                    "ar_sujet":    translations.get("ar_sujet", ""),
                    "ar_hash":     new_hash,
                }, update_modified=False)
                translated_count += 1
                frappe.db.commit()
        except Exception as e:
            errors.append(f"{row.name}: {str(e)}")
    return {"translated": translated_count, "errors": errors}


@frappe.whitelist()
def get_pos_invoice_totals(names):
    """Retourne les totaux (grand_total) pour une liste de POS Invoice.
    Utilise ignore_permissions pour éviter les erreurs d'accès sur les utilisateurs
    n'ayant pas le rôle POS Invoice.
    """
    import json
    if isinstance(names, str):
        names = json.loads(names)
    if not names:
        return []
    rows = frappe.db.get_all(
        "POS Invoice",
        filters=[["name", "in", names]],
        fields=["name", "grand_total"],
        ignore_permissions=True,
    )
    return rows


@frappe.whitelist()
def delete_pos_invoice(name):
    """Annule et supprime une POS Invoice (draft ou soumise)."""
    if not frappe.db.exists("POS Invoice", name):
        return {"status": "not_found"}

    doc = frappe.get_doc("POS Invoice", name)

    if doc.docstatus == 1:  # soumise → annuler d'abord
        doc.cancel()

    if doc.docstatus in (0, 2):  # brouillon ou annulée → supprimer
        frappe.delete_doc("POS Invoice", name, force=True, ignore_permissions=True)

    frappe.db.commit()
    return {"status": "deleted"}

@frappe.whitelist()
def get_customer_ristourne_dashboard(customer):
    APP_NAME = "booking_ristourne"
    is_installed = frappe.db.exists(
        "Installed Application",
        {"app_name": APP_NAME}
    )
    if not is_installed:
        return {}
    from booking_ristourne.ristourne import generate_ristourne_report
    from booking_ristourne.sales_order import get_available_for_sales_order
    current_ristourne = generate_ristourne_report(customer)
    ristourne_situation = get_available_for_sales_order(customer=customer)
    return {
        "current_ristourne": current_ristourne,
        "ristourne_situation": ristourne_situation
    }

@frappe.whitelist()
def get_user_pos_profile():
    """Retourne le POS Profile assigné à l'utilisateur courant, ou Vente Nizar par défaut."""
    DEFAULT_POS_PROFILE = "Vente Nizar"
    user = frappe.session.user
    if not user or user == "Guest":
        return DEFAULT_POS_PROFILE
    # Chercher un profil assigné directement à cet utilisateur
    profile = frappe.db.get_value(
        "POS Profile User",
        {"user": user},
        "parent"
    )
    if not profile:
        # Fallback : vérifier si le profil par défaut existe
        if frappe.db.exists("POS Profile", DEFAULT_POS_PROFILE):
            return DEFAULT_POS_PROFILE
    return profile or DEFAULT_POS_PROFILE


def on_delivery_note_cancel(doc, method=None):
	"""
	When a Delivery Note is cancelled via ERPNext standard cancel button,
	reset the workflow_state to 'Annulé' so the list view shows the correct status.
	"""
	if doc.workflow_state != "Annulé":
		frappe.db.set_value("Delivery Note", doc.name, "workflow_state", "Annulé")


def on_sales_order_cancel(doc, method=None):
	"""
	When a Sales Order is cancelled, ERPNext cascade-cancels linked Delivery Notes
	using a bulk method that bypasses the DN's own on_cancel/after_cancel hooks.
	This hook fires on the SO itself and fixes all linked DN workflow_states.
	"""
	linked_dns = frappe.db.sql("""
		SELECT DISTINCT dn.name
		FROM `tabDelivery Note` dn
		INNER JOIN `tabDelivery Note Item` dni ON dni.parent = dn.name
		WHERE dni.against_sales_order = %s
		  AND dn.docstatus = 2
		  AND dn.workflow_state != 'Annulé'
	""", doc.name, as_dict=True)

	for row in linked_dns:
		frappe.db.set_value("Delivery Note", row.name, "workflow_state", "Annulé")


# ---------------------------------------------------------------------------
# CAISSE ESPECES -- Dashboard API
# ---------------------------------------------------------------------------

@frappe.whitelist()
def get_caisse_dashboard(d1, d2):
    """
    Calls get_caisse_situation_api Server Script and returns structured caisse data.
    """
    frappe.has_permission("Caisse Especes Config", throw=True)

    # Server Scripts of type "API" must be executed via execute_method().
    # The script uses start_date / end_date as parameter names (visible in its code).
    # The document name has spaces: "get caisse situation api"
    frappe.form_dict["start_date"] = d1
    frappe.form_dict["end_date"]   = d2
    script_doc = frappe.get_doc("Server Script", "get caisse situation api")
    script_doc.execute_method()

    # API Server Scripts set frappe.response["message"] directly
    message = frappe.response.get("message") or []

    if isinstance(message, list):
        ventes_raw   = message[0] if len(message) > 0 else []
        achats_raw   = message[1] if len(message) > 1 else []
        depenses_raw = message[2] if len(message) > 2 else []
        versems_raw  = message[3] if len(message) > 3 else []
    else:
        ventes_raw   = message.get("ventes", [])
        achats_raw   = message.get("achats", [])
        depenses_raw = message.get("depenses", [])
        versems_raw  = message.get("versements", [])

    def flt(v):
        try:
            return float(v or 0)
        except Exception:
            return 0.0

    entrees_detail = []
    for fac in (ventes_raw or []):
        especes = flt(fac.get("especes", 0))
        if especes > 0:
            entrees_detail.append({
                "date":           str(fac.get("invoice_date", "")),
                "invoice_number": fac.get("invoice_number", ""),
                "erp_name":       fac.get("erp_name", ""),
                "client":         fac.get("client", ""),
                "montant":        especes,
            })

    sorties_achat = []
    for ach in (achats_raw or []):
        especes = flt(ach.get("especes", 0))
        if especes > 0:
            sorties_achat.append({
                "date":           str(ach.get("invoice_date", "")),
                "invoice_number": ach.get("invoice_number", ""),
                "supplier":       ach.get("supplier", ""),
                "montant":        especes,
            })

    sorties_dep = []
    for dep in (depenses_raw or []):
        especes = flt(dep.get("especes", 0))
        if especes > 0:
            sorties_dep.append({
                "date":                 str(dep.get("entry_date", "")),
                "journal_entry_number": dep.get("journal_entry_number", ""),
                "description":          dep.get("description", ""),
                "montant":              especes,
            })

    versements = []
    for ver in (versems_raw or []):
        montant = flt(ver.get("montant", 0))
        if montant > 0:
            versements.append({
                "date":                 str(ver.get("entry_date", "")),
                "journal_entry_number": ver.get("journal_entry_number", ""),
                "description":          ver.get("description", ""),
                "montant":              montant,
            })

    return {
        "entrees_detail": entrees_detail,
        "sorties_achat":  sorties_achat,
        "sorties_dep":    sorties_dep,
        "versements":     versements,
    }


@frappe.whitelist()
def get_caisse_config():
    """Returns saved Caisse Especes Config (dates + solde_initial + excluded_versements)."""
    frappe.has_permission("Caisse Especes Config", throw=True)
    try:
        doc = frappe.get_single("Caisse Especes Config")
        return {
            "date_debut": str(doc.date_debut) if doc.date_debut else None,
            "date_fin":   str(doc.date_fin)   if doc.date_fin   else None,
            "solde_initial": doc.solde_initial or 0,
            "excluded_versements": [
                {
                    "versement_ref": row.versement_ref,
                    "description":   row.description,
                    "montant":       row.montant,
                }
                for row in (doc.excluded_versements or [])
            ],
        }
    except Exception:
        return {"date_debut": None, "date_fin": None, "solde_initial": 0, "excluded_versements": []}


@frappe.whitelist()
def save_caisse_config(solde_initial, excluded_versements, date_debut=None, date_fin=None):
    """Saves dates + solde_initial + excluded_versements to Caisse Especes Config (Single)."""
    frappe.has_permission("Caisse Especes Config", ptype="write", throw=True)
    if isinstance(excluded_versements, str):
        excluded_versements = json.loads(excluded_versements)
    doc = frappe.get_single("Caisse Especes Config")
    if date_debut:
        doc.date_debut = date_debut
    if date_fin:
        doc.date_fin = date_fin
    doc.solde_initial = float(solde_initial or 0)
    doc.set("excluded_versements", [])
    for v in (excluded_versements or []):
        doc.append("excluded_versements", {
            "versement_ref": v.get("versement_ref", ""),
            "description":   v.get("description", ""),
            "montant":       float(v.get("montant", 0)),
        })
    doc.save(ignore_permissions=False)
    frappe.db.commit()
    return {"status": "ok"}


@frappe.whitelist()
def get_caisse_solde():
    """
    Number Card -- returns Solde Caisse.
    d1: from saved config (or 1st of current month if not set).
    d2: always last day of current month (dynamic).
    """
    frappe.has_permission("Caisse Especes Config", throw=True)
    import datetime
    import calendar
    try:
        config  = get_caisse_config()
        today   = datetime.date.today()
        last_day = calendar.monthrange(today.year, today.month)[1]
        d1 = config.get("date_debut") or today.replace(day=1).isoformat()
        d2 = today.replace(day=last_day).isoformat()   # always current month end
        data        = get_caisse_dashboard(d1, d2)
        initial     = float(config.get("solde_initial") or 0)
        excluded_refs = {v["versement_ref"] for v in config.get("excluded_versements", [])}
        entrees    = sum(float(r["montant"]) for r in data["entrees_detail"])
        sorties    = sum(float(r["montant"]) for r in data["sorties_achat"]) \
                   + sum(float(r["montant"]) for r in data["sorties_dep"])
        versements = sum(
            float(r["montant"]) for r in data["versements"]
            if (r.get("journal_entry_number") or r.get("ref", "")) not in excluded_refs
        )
        solde = round(initial + entrees - sorties - versements, 3)
        return {"value": solde, "route": "caisse-especes"}
    except Exception:
        return {"value": 0, "route": "caisse-especes"}


@frappe.whitelist()
def download_caisse_excel(d1, d2, solde_initial=0, excluded=None):
    """
    Export Excel de la Caisse Espèces : feuilles Entrées / Sorties / Versements
    + feuille Évolution avec le solde cumulé jour par jour et la courbe
    (graphique intégré au classeur). Reproduit exactement le calcul de la page :
    solde = solde_initial + cumul(entrées − sorties − versements non exclus).
    `solde_initial` et `excluded` (JSON list de refs) reflètent l'état courant
    de l'écran, même non enregistré.
    """
    frappe.has_permission("Caisse Especes Config", throw=True)

    import datetime
    from io import BytesIO

    from openpyxl import Workbook
    from openpyxl.chart import LineChart, Reference
    from openpyxl.styles import Font

    if isinstance(excluded, str):
        excluded = json.loads(excluded) if excluded.strip() else []
    excluded = set(excluded or [])
    solde_initial = float(solde_initial or 0)

    data = get_caisse_dashboard(d1, d2)
    bold = Font(bold=True)

    def fill_sheet(ws, headers, rows, widths, total_col=None):
        ws.append(headers)
        for cell in ws[1]:
            cell.font = bold
        for row in rows:
            ws.append(row)
        if rows and total_col is not None:
            total = round(sum(r[total_col] for r in rows), 3)
            total_row = [""] * len(headers)
            total_row[0] = "Total"
            total_row[total_col] = total
            ws.append(total_row)
            for cell in ws[ws.max_row]:
                cell.font = bold
        for i, width in enumerate(widths, start=1):
            ws.column_dimensions[chr(64 + i)].width = width

    # ---- Évolution (première feuille, avec la courbe)
    daily = {}
    for r in data["entrees_detail"]:
        daily.setdefault(r["date"], [0.0, 0.0, 0.0])[0] += float(r["montant"])
    for r in data["sorties_achat"] + data["sorties_dep"]:
        daily.setdefault(r["date"], [0.0, 0.0, 0.0])[1] += float(r["montant"])
    for r in data["versements"]:
        if (r.get("journal_entry_number") or "") not in excluded:
            daily.setdefault(r["date"], [0.0, 0.0, 0.0])[2] += float(r["montant"])

    wb = Workbook()
    ws = wb.active
    ws.title = "Évolution"
    ws.append(["Caisse Espèces — évolution du solde", f"du {d1} au {d2}"])
    ws["A1"].font = bold
    ws.append(["Solde initial", solde_initial])
    ws.append([])
    header_row = ws.max_row + 1
    ws.append(["Date", "Entrées", "Sorties", "Versements", "Solde"])
    for cell in ws[header_row]:
        cell.font = bold

    running = solde_initial
    day = frappe.utils.getdate(d1)
    end = frappe.utils.getdate(d2)
    while day <= end:
        e, s, v = daily.get(str(day), (0.0, 0.0, 0.0))
        running = round(running + e - s - v, 3)
        ws.append([str(day), round(e, 3), round(s, 3), round(v, 3), running])
        day += datetime.timedelta(days=1)
    last_row = ws.max_row
    ws.append([])
    ws.append(["Solde final", running])
    ws[ws.max_row][0].font = bold
    ws[ws.max_row][1].font = bold
    for col, width in zip("ABCDE", (14, 12, 12, 12, 12)):
        ws.column_dimensions[col].width = width

    chart = LineChart()
    chart.title = f"Solde Caisse — {d1} → {d2}"
    chart.y_axis.title = "Solde (DT)"
    chart.height = 9
    chart.width = 24
    chart.add_data(
        Reference(ws, min_col=5, min_row=header_row, max_row=last_row),
        titles_from_data=True,
    )
    chart.set_categories(Reference(ws, min_col=1, min_row=header_row + 1, max_row=last_row))
    ws.add_chart(chart, "G4")

    # ---- Journal : une ligne par transaction (client + libellé + solde cumulé)
    transactions = []
    for r in data["entrees_detail"]:
        transactions.append({
            "date": r["date"], "type": "Entrée", "tiers": r["client"],
            "libelle": r["invoice_number"] or r["erp_name"],
            "montant": float(r["montant"]), "sens": 1,
        })
    for r in data["sorties_achat"]:
        transactions.append({
            "date": r["date"], "type": "Sortie — Achat", "tiers": r["supplier"],
            "libelle": r["invoice_number"],
            "montant": float(r["montant"]), "sens": -1,
        })
    for r in data["sorties_dep"]:
        transactions.append({
            "date": r["date"], "type": "Sortie — Dépense", "tiers": "",
            "libelle": (r["description"] or r["journal_entry_number"] or "").replace("\n", " — "),
            "montant": float(r["montant"]), "sens": -1,
        })
    for r in data["versements"]:
        exclu = (r.get("journal_entry_number") or "") in excluded
        transactions.append({
            "date": r["date"],
            "type": "Versement (exclu)" if exclu else "Versement",
            "tiers": "",
            "libelle": (r["description"] or r["journal_entry_number"] or "").replace("\n", " — "),
            "montant": float(r["montant"]), "sens": 0 if exclu else -1,
        })
    transactions.sort(key=lambda t: t["date"])

    ws_j = wb.create_sheet("Journal", 1)
    ws_j.append(["Date", "Type", "Client / Fournisseur", "Libellé", "Montant", "Impact", "Solde"])
    for cell in ws_j[1]:
        cell.font = bold
    ws_j.append(["", "Solde initial", "", "", "", "", solde_initial])
    ws_j[2][1].font = bold
    ws_j[2][6].font = bold
    running_j = solde_initial
    for t in transactions:
        impact = round(t["sens"] * t["montant"], 3)
        running_j = round(running_j + impact, 3)
        ws_j.append([t["date"], t["type"], t["tiers"], t["libelle"],
                     round(t["montant"], 3), impact, running_j])
    ws_j.append(["", "Solde final", "", "", "", "", running_j])
    for cell in ws_j[ws_j.max_row]:
        cell.font = bold
    for col, width in zip("ABCDEFG", (12, 18, 34, 44, 12, 12, 12)):
        ws_j.column_dimensions[col].width = width

    # ---- Détails
    fill_sheet(
        wb.create_sheet("Entrées"),
        ["Date", "N° facture", "Pièce ERP", "Client", "Montant"],
        [[r["date"], r["invoice_number"], r["erp_name"], r["client"], round(float(r["montant"]), 3)]
         for r in data["entrees_detail"]],
        (12, 16, 20, 32, 12), total_col=4,
    )
    fill_sheet(
        wb.create_sheet("Sorties"),
        ["Type", "Date", "N° pièce", "Fournisseur / Description", "Montant"],
        [["Achat", r["date"], r["invoice_number"], r["supplier"], round(float(r["montant"]), 3)]
         for r in data["sorties_achat"]]
        + [["Dépense", r["date"], r["journal_entry_number"], r["description"], round(float(r["montant"]), 3)]
           for r in data["sorties_dep"]],
        (10, 12, 18, 40, 12), total_col=4,
    )
    ws_vers = wb.create_sheet("Versements")
    fill_sheet(
        ws_vers,
        ["Date", "N° pièce", "Description", "Montant", "Exclu du calcul"],
        [[r["date"], r["journal_entry_number"], r["description"], round(float(r["montant"]), 3),
          "Oui" if (r.get("journal_entry_number") or "") in excluded else "Non"]
         for r in data["versements"]],
        (12, 18, 40, 12, 14), total_col=3,
    )
    non_exclus = round(sum(
        float(r["montant"]) for r in data["versements"]
        if (r.get("journal_entry_number") or "") not in excluded
    ), 3)
    ws_vers.append(["dont non exclus (comptés dans le solde)", "", "", non_exclus])
    for cell in ws_vers[ws_vers.max_row]:
        cell.font = bold

    out = BytesIO()
    wb.save(out)
    frappe.response["filename"] = f"caisse-especes-{d1}-{d2}.xlsx"
    frappe.response["filecontent"] = out.getvalue()
    frappe.response["type"] = "binary"


# =============================================================================
# RDV Libre — Calendrier workspace button (bypasses sharing for allowed users)
# =============================================================================

_RDV_LIBRE_ALLOWED = {"economiqaquasolutions23@gmail.com", "Administrator"}


@frappe.whitelist()
def search_customer_all(doctype, txt, searchfield, start, page_len, filters):
    """
    Search ALL customers ignoring share/permission restrictions.
    Called by Frappe's search_widget when used as a link query.
    """
    rows = frappe.db.sql(
        """
        SELECT name, customer_name
        FROM `tabCustomer`
        WHERE (name LIKE %(txt)s OR customer_name LIKE %(txt)s OR custom_liste_telephone LIKE %(txt)s)
        ORDER BY name
        LIMIT %(page_len)s OFFSET %(start)s
        """,
        {"txt": f"%{txt}%", "page_len": int(page_len), "start": int(start)},
    )
    return rows


@frappe.whitelist()
def rdv_depuis_commande(sales_order):
    """Ce qu'il faut savoir d'une commande pour lui prendre un rendez-vous. -> dict.

    Le client, ses adresses, son secteur — et surtout LE TYPE D'INTERVENTION que ses lignes
    appellent, pour que la prise de rendez-vous n'oblige pas à relire la commande.

    ⚠️ LA RÈGLE N'EST PAS RÉÉCRITE ICI. Livraison et main d'œuvre se reconnaissent au GROUPE
    D'ARTICLE, et ces deux groupes sont déjà nommés dans `commande_alertes` — c'est la même
    lecture qui produit les anomalies « Livraison sans tâche » et « Main d'œuvre sans tâche »
    de la liste. Les recopier ici, c'est se garantir qu'un jour l'écran proposera Livraison
    pendant que la liste réclamera une installation.

    ⚠️ ET LA MAIN D'ŒUVRE PASSE AVANT, comme dans `_SQL_MOTIF`. Une commande qui porte les deux
    lignes est d'abord une pose : la livraison en fait partie, l'inverse n'est pas vrai.
    """
    from customization_app.commande_alertes import GROUPE_LIVRAISON, GROUPE_MAIN_OEUVRE

    # ⚠️ LE DROIT SE VÉRIFIE, MÊME SI LE BOUTON EST SUR UNE FICHE DÉJÀ OUVERTE. `get_customer_info_all`
    # rend les adresses SANS contrôle de permission — c'est voulu pour le parcours partenaire, mais
    # greffé sur une méthode qui accepte n'importe quel n° de commande, cela ouvrirait le carnet
    # d'adresses clients à tout utilisateur connecté qui devine un numéro.
    if not frappe.has_permission("Sales Order", "read", doc=sales_order):
        frappe.throw(_("Accès non autorisé à la commande {0}").format(sales_order),
                     frappe.PermissionError)

    commande = frappe.db.get_value("Sales Order", sales_order,
                                   ["name", "customer", "customer_name", "delivery_date"],
                                   as_dict=True)
    if not commande:
        frappe.throw(_("Commande introuvable : {0}").format(sales_order))

    groupes = set(frappe.db.sql_list(
        """SELECT DISTINCT i.item_group
           FROM `tabSales Order Item` si JOIN `tabItem` i ON i.name = si.item_code
           WHERE si.parent = %s""", sales_order))

    if GROUPE_MAIN_OEUVRE in groupes:
        type_intervention, motif = "Installation", GROUPE_MAIN_OEUVRE
    elif GROUPE_LIVRAISON in groupes:
        type_intervention, motif = "Livraison", GROUPE_LIVRAISON
    else:
        # Aucun des deux : on ne devine pas. L'écran laissera le choix par défaut, et
        # l'utilisateur tranchera — c'est plus honnête que de proposer au hasard.
        type_intervention, motif = None, None

    infos = get_customer_info_all(commande.customer) or {}
    return {
        "sales_order": commande.name,
        "customer": commande.customer,
        "customer_name": commande.customer_name,
        "delivery_date": str(commande.delivery_date or ""),
        "type_intervention": type_intervention,
        "motif": motif,
        "secteur": infos.get("secteur") or "",
        "addresses": infos.get("addresses") or [],
    }


@frappe.whitelist()
def get_customer_info_all(customer):
    """
    Return addresses, secteur and telephone for a customer, ignoring permissions.
    """
    addresses = frappe.db.sql(
        """
        SELECT a.name, a.address_line1, a.address_line2, a.city,
               a.pincode, a.state, a.country, a.custom_lien_google_map
        FROM `tabAddress` a
        JOIN `tabDynamic Link` dl ON dl.parent = a.name
        WHERE dl.link_doctype = 'Customer' AND dl.link_name = %s
        """,
        (customer,),
        as_dict=True,
    )

    cust = frappe.db.get_value(
        "Customer",
        customer,
        ["customer_name", "custom_liste_telephone"],
        as_dict=True,
    ) or {}

    # Secteur from first linked address (via Dynamic Link child table)
    secteur_row = frappe.db.sql(
        """
        SELECT a.custom_secteur
        FROM `tabAddress` a
        JOIN `tabDynamic Link` dl ON dl.parent = a.name
        WHERE dl.link_doctype = 'Customer' AND dl.link_name = %s
        AND a.custom_secteur IS NOT NULL AND a.custom_secteur != ''
        LIMIT 1
        """,
        (customer,),
    )
    secteur = secteur_row[0][0] if secteur_row else ""

    return {
        "addresses": addresses,
        "secteur": secteur,
        "telephone": cust.get("custom_liste_telephone") or "",
        "customer_name": cust.get("customer_name") or customer,
    }


def note_apres_rapport(rapport, note, qui, jour) -> str:
    """Le texte du rapport après une note de rattrapage : la note seule si le rapport était vide (ou déjà cette note),
    sinon le rapport d'origine puis « — Rattrapage (Salma, 05/12/2026) : la note ». PURE."""
    rapport, note = (rapport or "").strip(), (note or "").strip()
    if not rapport or rapport == note:
        return note
    if not note:
        return rapport
    return "{0}\n— Rattrapage ({1}, {2}) : {3}".format(rapport, qui or "?", frappe.utils.formatdate(jour, "dd/MM/yyyy"), note)


@frappe.whitelist()
def save_investigation_note(tache, note):
    """
    Save an investigation note on a Tache de travail and mark it as investigated.

    Le rapport déjà écrit sur la tâche (ce que le technicien ou le bureau a noté à l'annulation) est GARDÉ : la note
    s'ajoute à la suite, signée et datée. Avant le 05/12/2026 elle l'écrasait, et la raison du rendez-vous manqué
    était perdue au moment même où le client sortait de la liste.
    """
    doc = frappe.get_doc("Tache de travail", tache)
    doc.rapport_visite = note_apres_rapport(doc.rapport_visite, note, frappe.utils.get_fullname(frappe.session.user),
                                            frappe.utils.nowdate())
    doc.recontacte = "Investigué"
    doc.save(ignore_permissions=True)
    frappe.db.commit()
    return True


@frappe.whitelist()
def marquer_tache_rattrapee(tache, raison="planifié"):
    """
    Mark a Tache de travail as handled (planifié, contacté, etc.)
    so it disappears from the Rattrapage report (qui / quand gardés depuis le 05/10/2026).
    """
    _tracer_recontacte(tache, raison)
    frappe.db.commit()
    return True


# Liste Appels Rattrapage — client injoignable : le 1er appel sans réponse le LAISSE dans la liste (on rappellera),
# le 2e l'en SORT (demande du 05/10/2026).
RECONTACTE_1ER_APPEL = "1er appel sans réponse"
RECONTACTE_2E_APPEL = "2e appel sans réponse"


def _tracer_recontacte(tache, valeur):
    """recontacte + qui / quand, sans toucher à `modified` : la tâche elle-même n'a pas changé."""
    valeurs = {"recontacte": valeur}
    if frappe.db.has_column("Tache de travail", "recontacte_le"):
        valeurs.update({"recontacte_le": frappe.utils.now_datetime(), "recontacte_par": frappe.session.user})
    frappe.db.set_value("Tache de travail", tache, valeurs, update_modified=False)


@frappe.whitelist(methods=["POST"])
def appel_sans_reponse(taches):
    """Le client n'a pas répondu. `taches` : toutes ses cartes de la liste — on appelle un client, pas une tâche,
    ses autres rendez-vous manqués avancent avec. Jamais appelé → « 1er appel sans réponse » (reste dans la liste,
    avec qui / quand) ; déjà un 1er appel → « 2e appel sans réponse » (sort de la liste)."""
    if not frappe.has_permission("Tache de travail", "write"):
        frappe.throw(_("Vous ne pouvez pas modifier les tâches."), frappe.PermissionError)
    noms = sorted(set(frappe.parse_json(taches) if isinstance(taches, str) else (taches or [])))
    if not noms:
        frappe.throw(_("Aucune tâche indiquée."))
    rows = frappe.get_all("Tache de travail", filters={"name": ["in", noms]},
                          fields=["name", "custom_client", "status", "recontacte"])
    if len(rows) != len(noms):
        frappe.throw(_("Tâche introuvable : {0}").format(", ".join(set(noms) - {r.name for r in rows})))
    if len({r.custom_client for r in rows}) != 1:
        frappe.throw(_("Un seul client à la fois."))
    deja = [r for r in rows if r.status not in ("Open", "Cancelled") or (r.recontacte or "") not in ("", RECONTACTE_1ER_APPEL)]
    if deja:
        frappe.throw(_("Déjà sortie de la liste : {0}").format(
            ", ".join(f"{r.name} ({r.recontacte or r.status})" for r in deja)))
    nouveau = RECONTACTE_2E_APPEL if any(r.recontacte == RECONTACTE_1ER_APPEL for r in rows) else RECONTACTE_1ER_APPEL
    qui = frappe.utils.get_fullname(frappe.session.user)
    for r in rows:
        _tracer_recontacte(r.name, nouveau)
        frappe.get_doc({"doctype": "Comment", "comment_type": "Comment", "reference_doctype": "Tache de travail",
                        "reference_name": r.name,
                        "content": "📵 " + _("{0} — appel de {1} (Liste Appels Rattrapage){2}").format(
                            nouveau, qui, " : sort de la liste" if nouveau == RECONTACTE_2E_APPEL else "")
                        }).insert(ignore_permissions=True)
    return {"recontacte": nouveau, "sort": nouveau == RECONTACTE_2E_APPEL, "taches": noms}


# =====================================================================
#  RELANCE PAIEMENTS CLIENTS (Dettes / Chèques / Traites sans provision)
#  Source de vérité : écritures de paiement (Payment Entry) uniquement.
#  Lecture seule — aucune écriture comptable n'est modifiée.
# =====================================================================

# Comptes ciblés et leur clé logique + libellé court pour les messages.
RELANCE_ACCOUNTS = {
    "Dettes - A&S": {"key": "dettes", "label": "Dettes"},
    "Chèques sans provision - A&S": {"key": "cheques", "label": "Chèques sans provision"},
    "Traite Bancaire sans provision - A&S": {"key": "traites", "label": "Traites sans provision"},
}


def _relance_account_list():
    return list(RELANCE_ACCOUNTS.keys())


# Marqueur permettant de retrouver uniquement les commentaires créés par cette UI.
RELANCE_MARKER = "[RELANCE-PAIEMENT]"


def _log_relance_comment(customer, type_relance, note="", dettes=None, total=None):
    """
    Enregistre une trace de relance sous forme de commentaire sur la fiche client.
    Le contenu commence par RELANCE_MARKER pour pouvoir l'extraire ensuite.
    Format : [RELANCE-PAIEMENT] | <type> | <note> [| Sur : <dettes> | Dette ce jour : <total>] (relance_trace).
    """
    from customization_app import relance_trace as RT

    if not customer or not frappe.db.exists("Customer", customer):
        return
    cmt = frappe.get_doc({
        "doctype": "Comment",
        "comment_type": "Comment",
        "reference_doctype": "Customer",
        "reference_name": customer,
        "content": RT.composer(type_relance, note, dettes, total),
    })
    cmt.insert(ignore_permissions=True)
    return cmt.name


def _dettes_de_la_relance(customer, pieces):
    """(dettes dont on a parlé, dette totale du client à cet instant). `pieces` : n° de pièce retenus à l'écran —
    les montants sont RELUS ici, jamais repris de l'écran. `pieces` None = toutes ses dettes."""
    from customization_app import relance_trace as RT

    toutes = RT.dettes_du_detail(get_relance_detail(customer))
    retenues = toutes if pieces is None else [d for d in toutes if d["piece"] in set(pieces)]
    return retenues, round(sum(d["montant"] for d in toutes), 3)


@frappe.whitelist()
def enregistrer_relance_telephone(customer, commentaire="", dettes=None):
    """
    Enregistre une relance téléphonique : ajoute un commentaire tracé
    sur la fiche client avec la date courante.

    `dettes` (04/12/2026) : JSON des n° de pièce dont l'appel a parlé (les cases cochées de la fenêtre). La trace
    garde ces dettes, leur montant restant et la dette totale du client ce jour-là. Absent (ancien écran) : trace
    sans dette, comme avant.
    """
    if not customer:
        frappe.throw(_("Client manquant."))
    retenues, total = None, None
    if dettes is not None:
        if isinstance(dettes, str):
            dettes = json.loads(dettes or "[]")
        retenues, total = _dettes_de_la_relance(customer, [p for p in (dettes or []) if p])
    name = _log_relance_comment(customer, "Téléphone", commentaire, retenues, total)
    frappe.db.commit()
    return {"ok": True, "comment": name}


@frappe.whitelist()
def get_historique_relances(customer):
    """
    Retourne l'historique des relances de ce client (uniquement celles
    créées par cette interface), trié du plus récent au plus ancien.
    """
    from customization_app import relance_trace as RT

    if not customer:
        return []
    rows = frappe.db.sql(
        """
        SELECT name, content, creation, owner
        FROM `tabComment`
        WHERE reference_doctype = 'Customer'
          AND reference_name = %(cust)s
          AND comment_type = 'Comment'
          AND content LIKE %(marker)s
        ORDER BY creation DESC
        """,
        {"cust": customer, "marker": "%" + RELANCE_MARKER + "%"},
        as_dict=True,
    )
    out = []
    for r in rows:
        # Format : [RELANCE-PAIEMENT] | <type> | <note> [| Sur : <dettes> | Dette ce jour : <total>]
        t = RT.lire(r.content)
        out.append({
            "name": r.name,
            "date": frappe.utils.format_datetime(r.creation, "dd/MM/yyyy HH:mm"),
            "type": t["type"],
            "note": t["note"],
            # Sur quelles dettes portait la relance, et la dette totale du client ce jour-là (None : ancienne trace).
            "dettes": t["dettes"],
            "total": t["total"],
            "user": r.owner,
            "par": frappe.utils.get_fullname(r.owner) or r.owner,
        })
    return out


def _dernieres_relances(customers):
    """{client: {type, date, note, par, nb}} : la DERNIÈRE relance tracée par cette page (SMS, e-mail ou appel
    avec le commentaire pris au téléphone) et le nombre de relances — pour la voir dans la liste sans
    déplier le client (demande 08/10/2026)."""
    from customization_app import relance_trace as RT

    if not customers:
        return {}
    rows = frappe.db.sql(
        """
        SELECT reference_name, content, creation, owner
        FROM `tabComment`
        WHERE reference_doctype = 'Customer' AND reference_name IN %(cust)s
          AND comment_type = 'Comment' AND content LIKE %(marker)s
        ORDER BY creation DESC
        """,
        {"cust": list(customers), "marker": "%" + RELANCE_MARKER + "%"},
        as_dict=True,
    )
    out = {}
    for r in rows:
        if r.reference_name in out:
            out[r.reference_name]["nb"] += 1
            continue
        t = RT.lire(r.content)
        out[r.reference_name] = {
            "type": t["type"],
            "note": t["note"],
            "nb_dettes": len(t["dettes"]),
            "date": frappe.utils.format_datetime(r.creation, "dd/MM/yyyy HH:mm"),
            "par": frappe.utils.get_fullname(r.owner) or r.owner,
            "nb": 1,
        }
    return out


# ── Commentaires qui expliquent une dette (demande 08/10/2026) ─────────────────────────────────
# Une dette s'explique là où les gens écrivent : sur le paiement, la commande, la facture ou la tâche
# liés — notamment la justification saisie au comptage de la caisse (« 💵 Caisse du … — Dette hors
# Aramex … », publiée sur la commande ET la tâche). Les traces posées par le code sont écartées.
LONGUEUR_COMMENTAIRE = 600


def _pieces_des_paiements(vouchers):
    """{paiement: {(doctype, nom), …}} : le paiement lui-même, ses commandes (directes ou via la facture),
    ses factures et les tâches de ces commandes."""
    pieces = {v: {("Payment Entry", v)} for v in vouchers}
    if not vouchers:
        return pieces
    refs = frappe.db.sql(
        """SELECT parent, reference_doctype, reference_name FROM `tabPayment Entry Reference`
           WHERE parent IN %(v)s AND reference_doctype IN ('Sales Order', 'Sales Invoice')""",
        {"v": list(vouchers)}, as_dict=True)
    commandes = {}
    factures = {}
    for r in refs:
        pieces[r.parent].add((r.reference_doctype, r.reference_name))
        if r.reference_doctype == "Sales Order":
            commandes.setdefault(r.reference_name, set()).add(r.parent)
        else:
            factures.setdefault(r.reference_name, set()).add(r.parent)
    if factures:
        for row in frappe.db.sql(
                """SELECT DISTINCT parent, sales_order FROM `tabSales Invoice Item`
                   WHERE parent IN %(f)s AND IFNULL(sales_order, '') != ''""", {"f": list(factures)}, as_dict=True):
            for v in factures[row.parent]:
                pieces[v].add(("Sales Order", row.sales_order))
                commandes.setdefault(row.sales_order, set()).add(v)
    if commandes:
        for t in frappe.db.sql(
                """SELECT name, commande_client FROM `tabTache de travail` WHERE commande_client IN %(c)s""",
                {"c": list(commandes)}, as_dict=True):
            for v in commandes[t.commande_client]:
                pieces[v].add(("Tache de travail", t.name))
    return pieces


def _commentaires_des_paiements(pieces):
    """{paiement: [{texte, par, le, doctype, name, _tri}, …]} du plus récent au plus ancien. Un même texte publié
    sur la commande ET sur la tâche (justification de caisse) n'apparaît qu'une fois."""
    from customization_app.commentaires_commande import est_automatique

    par_doctype = {}
    for docs in pieces.values():
        for doctype, nom in docs:
            par_doctype.setdefault(doctype, set()).add(nom)
    if not par_doctype:
        return {}
    conds, valeurs = [], {}
    for i, (doctype, noms) in enumerate(par_doctype.items()):
        conds.append(f"(reference_doctype = %(dt{i})s AND reference_name IN %(n{i})s)")
        valeurs[f"dt{i}"], valeurs[f"n{i}"] = doctype, list(noms)
    rows = frappe.db.sql(
        f"""SELECT reference_doctype, reference_name, content, creation, owner, comment_by
            FROM `tabComment` WHERE comment_type = 'Comment' AND ({" OR ".join(conds)})
            ORDER BY creation DESC""", valeurs, as_dict=True)
    par_doc = {}
    for r in rows:
        texte = re.sub(r"\s+", " ", html.unescape(frappe.utils.strip_html((r.content or "").replace("<br>", " · ")))).strip()
        # Administrator = les scripts de maintenance (« Correction de numérotation… ») : pas l'explication d'une personne.
        if not texte or r.owner == "Administrator" or est_automatique(texte) or texte.startswith(RELANCE_MARKER):
            continue
        if len(texte) > LONGUEUR_COMMENTAIRE:
            texte = texte[:LONGUEUR_COMMENTAIRE - 1].rstrip() + "…"
        par_doc.setdefault((r.reference_doctype, r.reference_name), []).append({
            "texte": texte, "par": r.comment_by or frappe.utils.get_fullname(r.owner) or r.owner,
            "le": frappe.utils.format_datetime(r.creation, "dd/MM/yyyy HH:mm"), "_tri": str(r.creation),
            "doctype": r.reference_doctype, "name": r.reference_name})
    out = {}
    for v, docs in pieces.items():
        vus, liste = set(), []
        for c in sorted((c for d in docs for c in par_doc.get(d, [])), key=lambda c: c["_tri"], reverse=True):
            if c["texte"] in vus:
                continue
            vus.add(c["texte"])
            liste.append({k: c[k] for k in ("texte", "par", "le", "doctype", "name", "_tri")})
        if liste:
            out[v] = liste
    return out


def _commentaires_des_clients(customers):
    """{client: {nb, dernier}} : les commentaires des DETTES du client (lignes au débit des trois comptes),
    pour la pastille 💬 de la liste."""
    if not customers:
        return {}
    rows = frappe.db.sql(
        """
        SELECT DISTINCT gle.voucher_no AS voucher, COALESCE(origine.party, pe.party) AS customer
        FROM `tabGL Entry` gle
        INNER JOIN `tabPayment Entry` pe ON pe.name = gle.voucher_no
        LEFT JOIN `tabPayment Entry` origine
            ON pe.payment_type = 'Internal Transfer'
           AND pe.paid_from = 'Chèques sans provision - A&S'
           AND (origine.name = pe.custom_impaye_origine
                OR (pe.paid_to = 'Espèces - A&S' AND origine.name = pe.reference_no))
           AND origine.docstatus = 1
        WHERE gle.voucher_type = 'Payment Entry' AND gle.is_cancelled = 0 AND gle.debit > 0
          AND gle.account IN %(accounts)s
          AND COALESCE(origine.party_type, pe.party_type) = 'Customer'
          AND COALESCE(origine.party, pe.party) IN %(cust)s
        """,
        {"accounts": _relance_account_list(), "cust": list(customers)}, as_dict=True)
    client_de = {r.voucher: r.customer for r in rows}
    commentaires = _commentaires_des_paiements(_pieces_des_paiements(list(client_de)))
    out = {}
    for v, liste in commentaires.items():
        c = out.setdefault(client_de[v], {"vus": set(), "tous": []})
        for x in liste:
            if x["texte"] not in c["vus"]:
                c["vus"].add(x["texte"])
                c["tous"].append(x)
    for cust, c in out.items():
        c["tous"].sort(key=lambda x: x["_tri"], reverse=True)
        out[cust] = {"nb": len(c["tous"]), "dernier": c["tous"][0]}
    return out


@frappe.whitelist()
def envoyer_relance_test(telephone=None, email=None, message=None, channel="both"):
    """
    Envoi de TEST : envoie un message vers un numéro et/ou un email arbitraire,
    sans toucher à un client ni créer de trace. Sert à valider SMS / Email.
    """
    message = (message or "Ceci est un test de relance — AquaWorld & Servicing.").strip()
    channels = ["sms", "email"] if channel == "both" else [channel]
    sent, failed = [], []

    for ch in channels:
        try:
            # Même découpage que l'envoi réel : un test qui n'emprunte pas le même chemin ne
            # prouve rien de ce chemin-là.
            from customization_app.retenue_source import separer

            if ch == "sms":
                numeros = separer(telephone)
                if not numeros:
                    failed.append({"channel": "sms", "reason": "Téléphone manquant"})
                    continue
                from customization_app.customize_erpnext.doctype.compagne_sms.compagne_sms import (
                    _send_sms_with_fallback,
                )
                _send_sms_with_fallback(numeros, message)
                sent.append({"channel": "sms", "to": ", ".join(numeros)})
            elif ch == "email":
                adresses = separer(email)
                if not adresses:
                    failed.append({"channel": "email", "reason": "Email manquant"})
                    continue
                frappe.sendmail(
                    recipients=adresses,
                    subject="[TEST] Relance Paiements - AquaWorld & Servicing",
                    message=message.replace("\n", "<br>"),
                )
                sent.append({"channel": "email", "to": ", ".join(adresses)})
        except Exception as e:
            frappe.log_error(frappe.get_traceback(), "Relance Paiements: échec test")
            failed.append({"channel": ch, "reason": str(e)[:120]})

    return {"sent": sent, "failed": failed}



def _completer_coordonnees(clients):
    """Complète l'email et le téléphone depuis les CONTACTS liés. Modifie la liste sur place.

    ⚠️ `Customer.email_id` NE SUFFIT PAS, ET IL NE PEUT PAS SUFFIRE. C'est un champ en lecture
    seule, alimenté par `fetch_from = customer_primary_contact.email_id` : il reste vide tant
    qu'aucun CONTACT PRINCIPAL n'est désigné sur la fiche client — ce qui n'est presque jamais
    fait. Sur les 37 clients à relancer, 31 s'affichaient sans email ; 18 en avaient pourtant un
    sur un contact lié. « itkan sa » en portait DEUX (com-itkan@gnet.tn, khaledsg@itkan.com.tn)
    et l'écran annonçait « email manquant » devant les deux. Restaient 13 clients réellement sans
    aucune adresse nulle part — ceux-là, et eux seuls, méritent l'avertissement rouge.

    ⚠️ ON COMPLÈTE, ON N'ÉCRASE PAS. Une adresse posée sur la fiche client a été choisie par
    quelqu'un ; les contacts ne servent qu'à combler ce qui manque. Même règle pour le téléphone,
    qui vient déjà de `custom_liste_telephone` et fonctionne — il n'est complété que s'il est vide.

    Le relevé se fait en DEUX requêtes pour toute la liste, pas deux par client :
    cf. `retenue_source._coordonnees_des_contacts`, qui lit les tables d'adresses directement au
    lieu de suivre le chaînage des champs « principaux ».
    """
    from customization_app.retenue_source import _coordonnees_des_contacts

    manquants = [c["customer"] for c in clients
                 if not (c.get("email") or "").strip() or not (c.get("telephone") or "").strip()]
    if not manquants:
        return
    coord = _coordonnees_des_contacts(manquants)
    for c in clients:
        trouve = coord.get(c["customer"]) or {}
        if not (c.get("email") or "").strip():
            c["email"] = ", ".join(trouve.get("emails", []))
        if not (c.get("telephone") or "").strip():
            c["telephone"] = ", ".join(trouve.get("telephones", []))


@frappe.whitelist()
def get_relance_clients(search=None, customer_group=None, debt_type=None, avec_pertes=0):
    """
    `avec_pertes` (sa demande du 10/12/2026) : garder aussi les clients dont un impayé est PASSÉ EN PERTE (écriture
    « Perte de non paiement ») : clé `perte` {montant, pieces}, même quand leur solde est nul. Ils ne comptent dans aucun
    total ; la page les cache tant qu'on ne demande pas à les voir. Sans ce drapeau (les autres appelants) : rien ne change.

    Agrège, par client, les montants en attente sur les 3 comptes ciblés,
    en se basant UNIQUEMENT sur les écritures de paiement (Payment Entry).

    Le montant net par compte = SUM(debit) - SUM(credit) de la GL Entry,
    en récupérant le client via le Payment Entry (party_type = 'Customer').

    Retourne {"clients": [...], "kpi": {...}}.
    """
    accounts = _relance_account_list()

    rows = frappe.db.sql(
        """
        SELECT
            COALESCE(origine.party, pe.party) AS customer,
            cust.customer_name               AS customer_name,
            cust.customer_group              AS customer_group,
            cust.custom_liste_telephone      AS telephone,
            cust.email_id                    AS email,
            gle.account                      AS account,
            SUM(gle.debit - gle.credit)      AS montant
        FROM `tabGL Entry` gle
        INNER JOIN `tabPayment Entry` pe
            ON pe.name = gle.voucher_no
        LEFT JOIN `tabPayment Entry` origine
            ON pe.payment_type = 'Internal Transfer'
           AND pe.paid_from = 'Chèques sans provision - A&S'
           AND (origine.name = pe.custom_impaye_origine
                OR (pe.paid_to = 'Espèces - A&S' AND origine.name = pe.reference_no))
           AND origine.docstatus = 1
        LEFT JOIN `tabCustomer` cust
            ON cust.name = COALESCE(origine.party, pe.party)
        WHERE gle.voucher_type = 'Payment Entry'
          AND gle.is_cancelled = 0
          AND gle.account IN %(accounts)s
          AND COALESCE(origine.party_type, pe.party_type) = 'Customer'
          AND COALESCE(origine.party, pe.party) IS NOT NULL
        GROUP BY COALESCE(origine.party, pe.party), gle.account
        """,
        {"accounts": accounts},
        as_dict=True,
    )

    # Regroupement par client
    clients = {}
    for r in rows:
        cust = r.customer
        if cust not in clients:
            clients[cust] = {
                "customer": cust,
                "customer_name": r.customer_name or cust,
                "customer_group": r.customer_group or "",
                "telephone": r.telephone or "",
                "email": r.email or "",
                "dettes": 0.0,
                "cheques": 0.0,
                "traites": 0.0,
                "total": 0.0,
            }
        key = RELANCE_ACCOUNTS.get(r.account, {}).get("key")
        if key:
            clients[cust][key] += float(r.montant or 0)

    # Les pièces passées en PERTE DE NON PAIEMENT par une écriture de journal (mode « Perte de non
    # paiement », ou écriture ancienne taguée dans « Impayés soldés » : ACC-JV-2026-00200 soldait
    # 3 781 + 618 de 2024 et Relance les réclamait encore) ne sont plus dues.
    pertes = {}
    for p in _pertes_de_non_paiement():
        if p.customer in clients:
            clients[p.customer]["cheques"] -= p.restant
            pertes.setdefault(p.customer, []).append(p)

    # 💸 Les dettes de commande passées en perte par la direction (bouton de la page, 11/12/2026) : le client ne doit
    # plus rien — il n'est donc plus dans les écritures ci-dessus — mais la page doit pouvoir le montrer.
    if frappe.utils.cint(avec_pertes):
        from customization_app import perte_dette
        for client, lignes in perte_dette.lignes_pour_relance().items():
            if client not in clients:
                clients[client] = perte_dette.fiche_relance(client)
            pertes.setdefault(client, []).extend(lignes)

    # ⚠️ AVANT LE FILTRE, PAS APRÈS. La recherche texte compare aussi le TÉLÉPHONE : complété
    # ensuite, un client trouvé par un numéro venu de son contact resterait introuvable.
    _completer_coordonnees(list(clients.values()))

    # Total + arrondis + filtrage des soldes nuls/négatifs
    result = []
    for c in clients.values():
        c["total"] = round(c["dettes"] + c["cheques"] + c["traites"], 3)
        c["dettes"] = round(c["dettes"], 3)
        c["cheques"] = round(c["cheques"], 3)
        c["traites"] = round(c["traites"], 3)
        # 💸 Ses impayés passés en perte : montrés à part, si la page le demande.
        perte = _perte_du_client(pertes.get(c["customer"])) if frappe.utils.cint(avec_pertes) else None
        if perte:
            c["perte"] = perte
        if c["total"] <= 0.009 and not perte:
            continue  # rien à relancer

        # Filtre type de dette
        if debt_type == "dettes" and c["dettes"] <= 0.009:
            continue
        if debt_type == "cheques" and c["cheques"] <= 0.009 and not perte:
            continue
        if debt_type == "traites" and c["traites"] <= 0.009:
            continue

        # Filtre groupe client
        if customer_group and c["customer_group"] != customer_group:
            continue

        # Recherche texte (nom ou téléphone). Le TÉLÉPHONE se compare CHIFFRE À CHIFFRE : un
        # client porte souvent deux numéros séparés par un espace (« 52160305 98321753 ») et
        # l'employé tape le sien avec ou sans séparateurs.
        if search:
            s = search.strip().lower()
            hay = f"{c['customer_name']} {c['customer']} {c['telephone']}".lower()
            chiffres = re.sub(r"\D", "", s)
            tel = re.sub(r"\D", "", c["telephone"] or "")
            if s not in hay and not (len(chiffres) >= 3 and chiffres in tel):
                continue

        result.append(c)

    # Ce qui s'est dit sur ce client, visible sans le déplier (08/10/2026) : la dernière relance (avec le
    # commentaire pris au téléphone) et le dernier commentaire qui explique une de ses dettes.
    relances = _dernieres_relances([c["customer"] for c in result])
    commentaires = _commentaires_des_clients([c["customer"] for c in result])
    for c in result:
        c["derniere_relance"] = relances.get(c["customer"])
        c["commentaires"] = commentaires.get(c["customer"])

    # Politique de paiement (Config Prime) : les clients dont une vente a dépassé le délai de leur groupe, et la
    # ventilation de leur dette livré / pas livré / à rapprocher — AVANT les responsables, qui s'en servent.
    from customization_app import politique_paiement

    politique_paiement.completer_relance(result)

    # Qui relance la dette de qui (Config Prime, onglet « Suivi des paiements ») : le responsable de chaque
    # client, la part de chacun (grosse commande → celui qui l'a créée, 10/12/2026), la part « Pas livré » qui ne se
    # relance pas, et le résumé par personne. La page doit rester utilisable même si ce calcul échoue.
    suivi = {"responsables": [], "jours": None, "ras": None}
    try:
        from customization_app import relance_responsable

        suivi = relance_responsable.completer(result)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Relance paiements : responsable des dettes")

    # Tri par total décroissant
    result.sort(key=lambda x: x["total"], reverse=True)

    kpi = {
        "total_a_relancer": round(sum(c["total"] for c in result), 3),
        # Un client montré pour sa seule perte n'est pas « concerné » par la relance.
        "nb_clients": sum(1 for c in result if c["total"] > 0.009),
        "total_dettes": round(sum(c["dettes"] for c in result), 3),
        "total_cheques": round(sum(c["cheques"] for c in result), 3),
        "total_traites": round(sum(c["traites"] for c in result), 3),
        "total_livre": round(sum((c.get("dette_livree") or {}).get("livree", 0) for c in result), 3),
        "total_non_livre": round(sum((c.get("dette_livree") or {}).get("non_livree", 0) for c in result), 3),
        "total_a_rapprocher": round(sum((c.get("dette_livree") or {}).get("a_rapprocher", 0) for c in result), 3),
        # Ce qui se relance : la dette livrée + à rapprocher (sa demande du 10/12/2026 : pas le non livré).
        "total_relancable": round(sum(c.get("relancable", c["total"]) for c in result), 3),
        "nb_pas_livre": sum(1 for c in result if (c.get("pas_livre") or 0) > 0.009),
        "total_pertes": round(sum((c.get("perte") or {}).get("montant", 0) for c in result), 3),
        "nb_pertes": sum(1 for c in result if c.get("perte")),
    }

    return {"clients": result, "kpi": kpi, "suivi": suivi}


@frappe.whitelist()
def get_relance_detail(customer):
    """
    Détail de toutes les écritures de paiement (Payment Entry) d'un client
    sur les 3 comptes ciblés : date, compte, n° de pièce, débit/crédit,
    statut, remarque, et les pièces liées (Sales Order / Sales Invoice)
    via Payment Entry Reference.
    """
    accounts = _relance_account_list()

    rows = frappe.db.sql(
        """
        SELECT
            gle.posting_date                 AS posting_date,
            gle.account                      AS account,
            gle.voucher_type                 AS voucher_type,
            gle.voucher_no                   AS voucher_no,
            gle.debit                        AS debit,
            gle.credit                       AS credit,
            gle.remarks                      AS remarks,
            pe.docstatus                     AS docstatus,
            pe.reference_no                  AS reference_no,
            origine.name                     AS origine_impaye,
            pe.reference_date                AS reference_date,
            pe.remarks                       AS pe_remarks
        FROM `tabGL Entry` gle
        INNER JOIN `tabPayment Entry` pe
            ON pe.name = gle.voucher_no
        LEFT JOIN `tabPayment Entry` origine
            ON pe.payment_type = 'Internal Transfer'
           AND pe.paid_from = 'Chèques sans provision - A&S'
           AND (origine.name = pe.custom_impaye_origine
                OR (pe.paid_to = 'Espèces - A&S' AND origine.name = pe.reference_no))
           AND origine.docstatus = 1
        WHERE gle.voucher_type = 'Payment Entry'
          AND gle.is_cancelled = 0
          AND gle.account IN %(accounts)s
          AND COALESCE(origine.party_type, pe.party_type) = 'Customer'
          AND COALESCE(origine.party, pe.party) = %(customer)s
        ORDER BY gle.posting_date DESC, gle.voucher_no
        """,
        {"accounts": accounts, "customer": customer},
        as_dict=True,
    )

    # Pièces liées par Payment Entry
    voucher_nos = list({r.voucher_no for r in rows})
    refs_map = {}
    # Mapping voucher -> ensemble des Sales Orders concernées (pour les tâches)
    voucher_orders = {}
    all_orders = set()
    si_names = set()
    if voucher_nos:
        refs = frappe.db.sql(
            """
            SELECT parent, reference_doctype, reference_name, allocated_amount
            FROM `tabPayment Entry Reference`
            WHERE parent IN %(vouchers)s
            """,
            {"vouchers": voucher_nos},
            as_dict=True,
        )
        for ref in refs:
            refs_map.setdefault(ref.parent, []).append({
                "reference_doctype": ref.reference_doctype,
                "reference_name": ref.reference_name,
                "allocated_amount": float(ref.allocated_amount or 0),
            })
            if ref.reference_doctype == "Sales Order":
                voucher_orders.setdefault(ref.parent, set()).add(ref.reference_name)
                all_orders.add(ref.reference_name)
            elif ref.reference_doctype == "Sales Invoice":
                si_names.add((ref.parent, ref.reference_name))

    # Résoudre les Sales Orders à partir des Sales Invoice (via Sales Invoice Item)
    if si_names:
        si_list = list({s[1] for s in si_names})
        si_so = frappe.db.sql(
            """
            SELECT DISTINCT parent AS sales_invoice, sales_order
            FROM `tabSales Invoice Item`
            WHERE parent IN %(si)s AND sales_order IS NOT NULL AND sales_order != ''
            """,
            {"si": si_list},
            as_dict=True,
        )
        si_to_so = {}
        for row in si_so:
            si_to_so.setdefault(row.sales_invoice, set()).add(row.sales_order)
            all_orders.add(row.sales_order)
        for voucher, si_name in si_names:
            for so in si_to_so.get(si_name, []):
                voucher_orders.setdefault(voucher, set()).add(so)

    # Charger les Tâches de travail liées à ces Sales Orders
    orders_tasks = {}
    if all_orders:
        taches = frappe.db.sql(
            """
            SELECT name, commande_client, status, custom_type_dintervention,
                   starts_on, ends_on
            FROM `tabTache de travail`
            WHERE commande_client IN %(orders)s
            """,
            {"orders": list(all_orders)},
            as_dict=True,
        )
        for t in taches:
            orders_tasks.setdefault(t.commande_client, []).append({
                "name": t.name,
                "status": t.status,
                "type": t.custom_type_dintervention or "",
                "starts_on": str(t.starts_on) if t.starts_on else "",
                "ends_on": str(t.ends_on) if t.ends_on else "",
            })

    status_label = {0: "Brouillon", 1: "Validé", 2: "Annulé"}
    from customization_app.caisse_impayes import _soldes, IMPAYES
    restants = {p.name: float(p.restant) for p in _soldes(customer)}
    # Une pièce passée en PERTE DE NON PAIEMENT : une ligne « Journal Entry » datée crédite le
    # restant effacé, et la pièce n'a plus rien à relancer.
    for p in _pertes_de_non_paiement(customer):
        info = frappe.db.get_value("Journal Entry", p.je, ["posting_date", "user_remark"], as_dict=True) or {}
        rows.append(frappe._dict(
            posting_date=info.get("posting_date"), account=IMPAYES, voucher_type="Journal Entry",
            voucher_no=p.je, debit=0.0, credit=float(p.restant), remarks=info.get("user_remark") or "",
            docstatus=1, reference_no="", reference_date=info.get("posting_date"),
            pe_remarks=info.get("user_remark") or "", origine_impaye=p.name))
        restants[p.name] = 0.0
    rows.sort(key=lambda r: (str(r.posting_date or ""), r.voucher_no), reverse=True)

    commentaires = _commentaires_des_paiements(
        _pieces_des_paiements([r.voucher_no for r in rows if r.voucher_type == "Payment Entry"]))

    detail = []
    running = 0.0
    # Calcul du solde cumulé chronologique (du plus ancien au plus récent)
    for r in reversed(rows):
        running += float(r.debit or 0) - float(r.credit or 0)
        r["_balance"] = round(running, 3)

    for r in rows:
        # Tâches de travail liées à cette ligne (via les Sales Orders de la pièce)
        line_orders = voucher_orders.get(r.voucher_no, set())
        line_tasks = []
        seen_tasks = set()
        for so in line_orders:
            for t in orders_tasks.get(so, []):
                if t["name"] in seen_tasks:
                    continue
                seen_tasks.add(t["name"])
                line_tasks.append({**t, "sales_order": so})

        detail.append({
            "posting_date": str(r.posting_date) if r.posting_date else "",
            "account": r.account,
            "account_label": RELANCE_ACCOUNTS.get(r.account, {}).get("label", r.account),
            "voucher_type": r.voucher_type,
            "voucher_no": r.voucher_no,
            "debit": float(r.debit or 0),
            "credit": float(r.credit or 0),
            "balance": r.get("_balance", 0),
            "docstatus": status_label.get(r.docstatus, "?"),
            "reference_no": r.reference_no or "",
            "remarks": (r.pe_remarks or r.remarks or "").strip(),
            "references": (refs_map.get(r.voucher_no, []) +
                           ([{"reference_doctype": "Payment Entry", "reference_name": r.origine_impaye}]
                            if r.origine_impaye else [])),
            "tasks": line_tasks,
            "commentaires": commentaires.get(r.voucher_no, []),
            "restant_impaye": (restants.get(r.voucher_no, 0)
                               if r.account == IMPAYES and not r.origine_impaye else None),
            "commandes": sorted(line_orders),
        })

    # 📦 Une dette dont TOUTES les commandes ne sont pas encore livrées ne se relance pas (sa demande du 10/12/2026) :
    # marquée « pas livré », décochée par défaut à l'écran et écartée des messages. Une panne ici ne marque rien.
    try:
        from customization_app.relance_responsable import commandes_pas_livrees, piece_pas_livree

        pas_livrees = commandes_pas_livrees(all_orders)
        for x in detail:
            x["pas_livre"] = (x["debit"] - x["credit"]) > 0.009 and piece_pas_livree(x["commandes"], pas_livrees)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Relance paiements : dettes pas livrées")

    return detail


def _perte_du_client(lignes):
    """{montant, pieces: [{piece, montant, date, reference_no, je}]} — les impayés d'un client passés en perte."""
    if not lignes:
        return None
    pieces = [{"piece": p.name, "montant": round(float(p.restant or 0), 3), "date": str(p.get("posting_date") or ""),
               "reference_no": p.get("reference_no") or "", "je": p.je,
               # Dette de commande passée en perte par la direction : sa décision, pour pouvoir la défaire.
               "decision": p.get("decision") or "", "impact": p.get("impact"), "motif": p.get("motif") or ""}
              for p in lignes]
    montant = round(sum(x["montant"] for x in pieces), 3)
    return {"montant": montant, "pieces": pieces} if montant > 0.009 else None


def _pertes_de_non_paiement(customer=None, vouchers=None):
    """Les pièces impayées effacées par une écriture « Perte de non paiement » (`custom_impayes_soldes`)
    avec le restant qu'elle a effacé (`restant`, transferts partiels déduits) et l'écriture (`je`)."""
    from customization_app.caisse_impayes import _soldes, pieces_soldees_par_journal

    soldees = pieces_soldees_par_journal()
    if vouchers is not None:
        soldees = {k: v for k, v in soldees.items() if k in vouchers}
    if not soldees:
        return []
    out = []
    for piece, je in soldees.items():
        party = frappe.db.get_value("Payment Entry", piece, "party")
        if not party or (customer and party != customer):
            continue
        for p in _soldes(party, piece, inclure_soldees=True):
            p["je"] = je
            out.append(p)
    return out


def _repartition_par_compte(customer, vouchers=None):
    """Les montants dus par nature, éventuellement restreints à certaines pièces.
    -> {dettes, cheques, traites, total}.

    Sert la relance SUR UNE SÉLECTION : un client qui doit 3 379 TND répartis sur cinq pièces peut
    n'être relancé que sur celle qui pose problème, et le message doit alors annoncer le montant de
    cette pièce-là — pas l'ardoise entière, qui rendrait la relance incompréhensible.
    """
    montants = {"dettes": 0.0, "cheques": 0.0, "traites": 0.0}
    if vouchers is not None and not vouchers:
        return {**montants, "total": 0.0}
    accounts = _relance_account_list()
    rows = frappe.db.sql(
        """
        SELECT gle.account AS account, SUM(gle.debit - gle.credit) AS montant
        FROM `tabGL Entry` gle
        INNER JOIN `tabPayment Entry` pe ON pe.name = gle.voucher_no
        LEFT JOIN `tabPayment Entry` origine
            ON pe.payment_type = 'Internal Transfer'
           AND pe.paid_from = 'Chèques sans provision - A&S'
           AND (origine.name = pe.custom_impaye_origine
                OR (pe.paid_to = 'Espèces - A&S' AND origine.name = pe.reference_no))
           AND origine.docstatus = 1
        WHERE gle.voucher_type = 'Payment Entry'
          AND gle.is_cancelled = 0
          AND gle.account IN %(accounts)s
          AND COALESCE(origine.party_type, pe.party_type) = 'Customer'
          AND COALESCE(origine.party, pe.party) = %(customer)s
          {filtre_pieces}
        GROUP BY gle.account
        """.format(filtre_pieces="AND (gle.voucher_no IN %(vouchers)s OR origine.name IN %(vouchers)s)" if vouchers else ""),
        {"accounts": accounts, "customer": customer, "vouchers": vouchers},
        as_dict=True,
    )
    for r in rows:
        cle = RELANCE_ACCOUNTS.get(r.account, {}).get("key")
        if cle:
            montants[cle] = round(float(r.montant or 0), 3)
    for p in _pertes_de_non_paiement(customer, vouchers):
        montants["cheques"] = round(montants["cheques"] - float(p.restant), 3)
    montants["total"] = round(sum(montants.values()), 3)
    return montants


def _build_relance_message(client, vouchers=None):
    """Construit le message de relance personnalisé à partir d'une ligne client.

    `vouchers` restreint le détail aux pièces retenues ; les montants du `client` doivent déjà
    correspondre à cette même sélection (cf. `_repartition_par_compte`), sinon le message
    annoncerait un total qui ne cadre pas avec les lignes qu'il énumère.
    """
    parts = []
    if float(client.get("dettes") or 0) > 0.009:
        parts.append(f"Dettes: {_fmt_tnd(client['dettes'])} TND")
    if float(client.get("cheques") or 0) > 0.009:
        parts.append(f"Chèques sans provision: {_fmt_tnd(client['cheques'])} TND")
    if float(client.get("traites") or 0) > 0.009:
        parts.append(f"Traites sans provision: {_fmt_tnd(client['traites'])} TND")
    repartition = ", ".join(parts)
    nom = client.get("customer_name") or client.get("customer") or "Client"
    total = _fmt_tnd(client.get("total") or 0)

    # Détail par paiement (montant + facture/commande liée + total de la pièce)
    detail_txt = ""
    details = _get_payment_details_for_message(client.get("customer"), vouchers)
    if details:
        lignes = []
        for d in details:
            piece = d["fac_name"] or d["doc_ref"] or "—"
            date_txt = f"{_fmt_date(d['posting_date'])} " if d.get("posting_date") else ""
            if d["doc_total"]:
                lignes.append(
                    f"- {date_txt}{_fmt_tnd(d['montant'])} TND ({piece}, "
                    f"total {_fmt_tnd(d['doc_total'])} TND)"
                )
            else:
                lignes.append(f"- {date_txt}{_fmt_tnd(d['montant'])} TND ({piece})")
        detail_txt = "\nDétail des paiements :\n" + "\n".join(lignes) + "\n"

    return (
        f"Bonjour {nom}, sauf erreur de notre part, votre situation présente "
        f"un montant en attente de règlement de {total} TND, réparti comme suit : "
        f"{repartition}.\n{detail_txt}"
        f"Merci de bien vouloir régulariser votre situation. "
        f"AquaWorld & Servicing."
    )


def _fac_display_name(numero, posting_date):
    """Construit le nom de facture FAC-{mois}-{année}-{numéro sur 5 chiffres}
    à partir de custom_numero_facture et posting_date."""
    try:
        dt = frappe.utils.getdate(posting_date)
        num = str(int(numero)).zfill(5) if numero else ""
        if not num:
            return ""
        return f"FAC-{dt.month:02d}-{dt.year}-{num}"
    except Exception:
        return str(numero or "")


def _get_payment_details_for_message(customer, vouchers=None):
    """Pour chaque écriture de paiement ciblée du client, retourne le montant,
    la facture/commande liée et le total de cette pièce.

    `vouchers` restreint le relevé à certaines pièces : c'est ce qui permet de relancer sur UNE
    dette plutôt que sur toutes. Une liste vide n'est pas « toutes » mais « aucune » — confondre
    les deux ferait relancer sur l'ardoise entière un client dont on n'a rien coché.
    """
    if not customer:
        return []
    if vouchers is not None and not vouchers:
        return []
    accounts = _relance_account_list()
    rows = frappe.db.sql(
        """
        SELECT gle.voucher_no               AS voucher_no,
               gle.posting_date             AS posting_date,
               SUM(gle.debit - gle.credit)  AS montant
        FROM `tabGL Entry` gle
        INNER JOIN `tabPayment Entry` pe ON pe.name = gle.voucher_no
        WHERE gle.voucher_type = 'Payment Entry'
          AND gle.is_cancelled = 0
          AND gle.account IN %(accounts)s
          AND pe.party_type = 'Customer'
          AND pe.party = %(customer)s
          {filtre_pieces}
        GROUP BY gle.voucher_no
        HAVING montant > 0.009
        ORDER BY gle.posting_date
        """.format(filtre_pieces="AND gle.voucher_no IN %(vouchers)s" if vouchers else ""),
        {"accounts": accounts, "customer": customer, "vouchers": vouchers},
        as_dict=True,
    )
    if not rows:
        return []

    vouchers = [r.voucher_no for r in rows]
    refs = frappe.db.sql(
        """SELECT parent, reference_doctype, reference_name
           FROM `tabPayment Entry Reference` WHERE parent IN %(v)s""",
        {"v": vouchers},
        as_dict=True,
    )
    ref_by_voucher = {}
    si_names, so_names = set(), set()
    for ref in refs:
        ref_by_voucher.setdefault(ref.parent, []).append(ref)
        if ref.reference_doctype == "Sales Invoice":
            si_names.add(ref.reference_name)
        elif ref.reference_doctype == "Sales Order":
            so_names.add(ref.reference_name)

    # Commandes -> factures liées (via Sales Invoice Item)
    so_info, so_to_si = {}, {}
    if so_names:
        for s in frappe.db.sql(
            "SELECT name, grand_total FROM `tabSales Order` WHERE name IN %(n)s",
            {"n": list(so_names)}, as_dict=True,
        ):
            so_info[s.name] = s
        for row in frappe.db.sql(
            """SELECT sales_order, parent AS si FROM `tabSales Invoice Item`
               WHERE sales_order IN %(n)s AND sales_order != ''""",
            {"n": list(so_names)}, as_dict=True,
        ):
            so_to_si.setdefault(row.sales_order, row.si)
            si_names.add(row.si)

    si_info = {}
    if si_names:
        for s in frappe.db.sql(
            """SELECT name, custom_numero_facture, posting_date, grand_total
               FROM `tabSales Invoice` WHERE name IN %(n)s""",
            {"n": list(si_names)}, as_dict=True,
        ):
            si_info[s.name] = s

    details = []
    for r in rows:
        refs_v = ref_by_voucher.get(r.voucher_no, [])
        si_ref = next((x for x in refs_v if x.reference_doctype == "Sales Invoice"), None)
        so_ref = next((x for x in refs_v if x.reference_doctype == "Sales Order"), None)

        fac_name, doc_ref, doc_total = "", "", 0.0
        if si_ref and si_ref.reference_name in si_info:
            s = si_info[si_ref.reference_name]
            fac_name = _fac_display_name(s.custom_numero_facture, s.posting_date)
            doc_total = float(s.grand_total or 0)
        elif so_ref:
            so = so_info.get(so_ref.reference_name)
            doc_total = float(so.grand_total or 0) if so else 0.0
            doc_ref = f"Commande {so_ref.reference_name}"
            si_name = so_to_si.get(so_ref.reference_name)
            if si_name and si_name in si_info:
                s = si_info[si_name]
                fac_name = _fac_display_name(s.custom_numero_facture, s.posting_date)

        details.append({
            "montant": round(float(r.montant or 0), 3),
            "posting_date": str(r.posting_date) if r.posting_date else "",
            "fac_name": fac_name,
            "doc_ref": doc_ref,
            "doc_total": round(doc_total, 3),
        })
    return details


def _fmt_tnd(val):
    try:
        return f"{float(val):,.3f}".replace(",", " ").replace(".", ",")
    except Exception:
        return str(val)


def _fmt_date(val):
    """Formate une date en JJ/MM/AAAA pour les messages."""
    try:
        return frappe.utils.getdate(val).strftime("%d/%m/%Y")
    except Exception:
        return str(val or "")


@frappe.whitelist()
def preparer_messages_relance(customers, selections=None):
    """
    Prépare les messages de relance personnalisés pour une liste de clients.
    `customers`  : JSON list de noms de clients (Customer.name).
    `selections` : JSON dict {client: [n° de pièce, ...]} — les dettes RETENUES pour ce client.
                   Absent ou client absent du dict = toutes ses dettes.
    Retourne une liste {customer, customer_name, telephone, email, message, total, pieces}.

    ⚠️ UNE SÉLECTION VIDE N'EST PAS « TOUTES ». Le client qui décoche tout ne veut relancer sur
    rien : lui envoyer l'ardoise entière serait l'inverse de ce qu'il a demandé. Le client est
    donc écarté, et l'écran le dit.
    """
    if isinstance(customers, str):
        customers = json.loads(customers)
    if isinstance(selections, str):
        selections = json.loads(selections or "null")
    selections = selections or {}

    data = get_relance_clients()
    by_name = {c["customer"]: c for c in data["clients"]}

    out = []
    for cust in customers:
        c = by_name.get(cust)
        if not c:
            continue
        pieces = selections.get(cust)
        if pieces is None and (c.get("pas_livre") or 0) > 0.009:
            # 📦 Rien de choisi à l'écran : on relance tout SAUF la dette sur des produits pas encore livrés.
            pieces = _pieces_livrees_a_relancer(cust)
            if pieces is not None and not pieces:
                continue  # tout est « pas livré » : rien à relancer
        if pieces is None:
            montants, retenues = c, None
        else:
            pieces = [p for p in pieces if p]
            if not pieces:
                continue  # rien de coché : ce client n'est pas relancé
            montants = {**c, **_repartition_par_compte(cust, pieces)}
            retenues = pieces
        out.append({
            "customer": c["customer"],
            "customer_name": c["customer_name"],
            "telephone": c["telephone"],
            "email": c["email"],
            "total": montants["total"],
            "pieces": retenues or [],
            # Pour la trace de l'envoi : « toutes » ses dettes, ou seulement les pièces retenues (relance_trace).
            "dettes": "toutes" if retenues is None else retenues,
            "message": _build_relance_message(montants, retenues),
        })
    return out


def _pieces_livrees_a_relancer(customer):
    """Les dettes d'un client à relancer quand l'écran n'en a pas choisi : toutes ses dettes sauf celles « pas livré »
    (`get_relance_detail`). None si aucune n'est marquée « pas livré » (ou si la lecture échoue) : toutes ses dettes."""
    try:
        rows = get_relance_detail(customer)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Relance paiements : dettes pas livrées (messages)")
        return None
    dettes = [x for x in rows if ((x["restant_impaye"] if x.get("restant_impaye") is not None else x["debit"] - x["credit"])) > 0.009]
    if not any(x.get("pas_livre") for x in dettes):
        return None
    return [x["voucher_no"] for x in dettes if not x.get("pas_livre")]


@frappe.whitelist()
def envoyer_relance(payload, channel="sms"):
    """
    Envoie les relances.
    `payload` : JSON list de {customer, telephone, email, message, dettes}.
    `channel` : 'sms', 'email' ou 'both' (SMS + Email).
    Retourne {sent: [...], failed: [...]}.
    """
    if isinstance(payload, str):
        payload = json.loads(payload)

    # Canaux à utiliser
    channels = ["sms", "email"] if channel == "both" else [channel]

    sent, failed = [], []

    # ⚠️ UN CHAMP DE COORDONNÉES CONTIENT PLUSIEURS DESTINATAIRES, ET LES PASSER EN BLOC N'ATTEINT
    # PERSONNE. `custom_liste_telephone` porte « 98366053\n71854009 » : envoyé tel quel, le SMS
    # visait un numéro qui n'existe pas — le défaut est nommé dans `retenue_source.separer`, et
    # cette page-ci ne l'avait jamais corrigé. L'email a désormais le même profil, puisque les
    # adresses viennent des contacts liés et qu'un client peut en avoir deux (« itkan sa »).
    from customization_app.retenue_source import separer

    def _dettes_item(item):
        """(dettes, total) de la trace : ce sur quoi porte le message (`dettes` : « toutes » ou les n° de pièce
        retenus, donné par `preparer_messages_relance`). Sans cette clé (ancien écran), ou si la relecture échoue :
        trace sans dette — le message est déjà parti, sa trace ne doit pas se perdre."""
        d = item.get("dettes")
        if d is None:
            return None, None
        try:
            return _dettes_de_la_relance(item.get("customer"), None if d == "toutes" else [p for p in d if p])
        except Exception:
            return None, None

    def _send_sms(item):
        numeros = separer(item.get("telephone"))
        if not numeros:
            failed.append({"customer": item.get("customer"), "reason": "Téléphone manquant (SMS)"})
            return
        from customization_app.customize_erpnext.doctype.compagne_sms.compagne_sms import (
            _send_sms_with_fallback,
        )
        _send_sms_with_fallback(numeros, item["_message"])
        a = ", ".join(numeros)
        sent.append({"customer": item.get("customer"), "channel": "sms", "to": a})
        _log_relance_comment(item.get("customer"), "SMS", f"Envoyé au {a}", *_dettes_item(item))

    def _send_email(item):
        adresses = separer(item.get("email"))
        if not adresses:
            failed.append({"customer": item.get("customer"), "reason": "Email manquant (Email)"})
            return
        frappe.sendmail(
            recipients=adresses,
            subject="Régularisation de votre situation - AquaWorld & Servicing",
            message=item["_message"].replace("\n", "<br>"),
            reference_doctype="Customer",
            reference_name=item.get("customer"),
        )
        a = ", ".join(adresses)
        sent.append({"customer": item.get("customer"), "channel": "email", "to": a})
        _log_relance_comment(item.get("customer"), "Email", f"Envoyé à {a}", *_dettes_item(item))

    for item in payload:
        cust = item.get("customer")
        message = (item.get("message") or "").strip()
        if not message:
            failed.append({"customer": cust, "reason": "Message vide"})
            continue
        item["_message"] = message

        for ch in channels:
            try:
                if ch == "sms":
                    _send_sms(item)
                elif ch == "email":
                    _send_email(item)
                else:
                    failed.append({"customer": cust, "reason": f"Canal inconnu: {ch}"})
            except Exception as e:
                frappe.log_error(frappe.get_traceback(), "Relance Paiements: échec envoi")
                failed.append({"customer": cust, "reason": f"{ch}: {str(e)[:100]}"})

    frappe.db.commit()
    return {"sent": sent, "failed": failed}


# ---------------------------------------------------------------------------
#  Saisie groupée des prix de vente (popup sur la fiche Item)
# ---------------------------------------------------------------------------

#: Marge sous laquelle l'enregistrement est BLOQUÉ (taux de marge sur prix de vente), en %.
MARGE_BLOCK_PCT = 5.0
#: Marge minimale "rouge" (avertissement, non bloquant), en %.
MARGE_MIN_PCT = 15.0
#: Marge préférée, en % — avertissement (non bloquant) sous ce seuil.
MARGE_PREF_PCT = 25.0
#: TVA par défaut si l'article n'a pas d'Item Tax Template.
TVA_DEFAUT_PCT = 19.0


def _get_item_vat_rate(item_code, default=19.0):
    """Taux de TVA de l'article (via son Item Tax Template), sinon `default`."""
    tpl = frappe.db.get_value(
        "Item Tax", {"parenttype": "Item", "parent": item_code}, "item_tax_template"
    )
    if tpl:
        rate = frappe.db.get_value(
            "Item Tax Template Detail", {"parent": tpl}, "tax_rate"
        )
        if rate is not None:
            return flt(rate)
    return flt(default)


def _get_item_valuation_rate(item_code, fallback=0.0):
    """
    Dernière valorisation "réelle" de l'article :
      1) moyenne pondérée par la quantité en stock (Bin, actual_qty > 0)
      2) repli : dernière Stock Ledger Entry non annulée
      3) repli : champ Item.valuation_rate (souvent 0 / non maintenu)
    """
    bins = frappe.get_all(
        "Bin",
        filters={"item_code": item_code, "actual_qty": [">", 0]},
        fields=["actual_qty", "valuation_rate"],
    )
    total_qty = sum(flt(b.actual_qty) for b in bins)
    if total_qty:
        total_val = sum(flt(b.actual_qty) * flt(b.valuation_rate) for b in bins)
        return total_val / total_qty

    last_sle = frappe.get_all(
        "Stock Ledger Entry",
        filters={"item_code": item_code, "is_cancelled": 0},
        fields=["valuation_rate"],
        order_by="posting_date desc, posting_time desc, creation desc",
        limit=1,
    )
    if last_sle and flt(last_sle[0].valuation_rate):
        return flt(last_sle[0].valuation_rate)

    return flt(fallback)


@frappe.whitelist()
def get_item_selling_prices(item_code):
    """
    Retourne, pour un article, toutes les listes de prix de VENTE (selling=1, enabled=1)
    avec le prix actuel s'il existe, plus la dernière valorisation et le dernier prix d'achat.
    Sert à alimenter le popup "Prix de vente" de la fiche Item.
    """
    if not item_code:
        frappe.throw(_("Article manquant."))

    item = frappe.db.get_value(
        "Item", item_code,
        ["valuation_rate", "last_purchase_rate", "stock_uom", "sales_uom"],
        as_dict=True,
    )
    if not item:
        frappe.throw(_("Article introuvable : {0}").format(item_code))

    uom = item.sales_uom or item.stock_uom

    valuation = _get_item_valuation_rate(item_code, fallback=item.valuation_rate)
    # Coût de revient HT pour le calcul de marge : valorisation, sinon dernier prix d'achat
    cost = valuation if valuation > 0 else flt(item.last_purchase_rate)
    tva = _get_item_vat_rate(item_code, default=TVA_DEFAUT_PCT)

    price_lists = frappe.get_all(
        "Price List",
        filters={"selling": 1, "enabled": 1},
        fields=["name", "currency"],
        order_by="name asc",
    )

    rows = []
    for pl in price_lists:
        existing = frappe.db.get_value(
            "Item Price",
            {"item_code": item_code, "price_list": pl.name, "selling": 1},
            ["name", "price_list_rate", "currency"],
            as_dict=True,
        )
        rate = existing.price_list_rate if existing else None

        # Marge (taux sur PV) calculée côté serveur si un prix existe et un coût est connu
        marge = None
        if rate and cost > 0:
            pv_ht = flt(rate) / (1 + tva / 100.0)
            if pv_ht > 0:
                marge = round((pv_ht - cost) / pv_ht * 100.0, 1)

        rows.append({
            "price_list": pl.name,
            "currency": (existing.currency if existing else None) or pl.currency,
            "rate": rate,
            "marge": marge,
            "item_price": existing.name if existing else None,
        })

    return {
        "item_code": item_code,
        "uom": uom,
        "valuation_rate": valuation,
        "last_purchase_rate": item.last_purchase_rate,
        "tva": _get_item_vat_rate(item_code, default=TVA_DEFAUT_PCT),
        "cost": cost,
        "marge_block": MARGE_BLOCK_PCT,
        "marge_min": MARGE_MIN_PCT,
        "marge_pref": MARGE_PREF_PCT,
        "price_lists": rows,
    }


@frappe.whitelist()
def save_item_selling_prices(item_code, prices):
    """
    Upsert des prix de vente d'un article.
    `prices` : JSON list de {price_list, rate}.
    Règle : si un Item Price (article, liste, selling) existe -> mise à jour du taux ;
            sinon -> création. Tous les prix de vente sont obligatoires (vérif serveur).
    Retourne {updated: [...], created: [...]}.
    """
    if isinstance(prices, str):
        prices = json.loads(prices)
    if not item_code:
        frappe.throw(_("Article manquant."))

    item = frappe.db.get_value(
        "Item", item_code, ["stock_uom", "sales_uom"], as_dict=True
    )
    if not item:
        frappe.throw(_("Article introuvable : {0}").format(item_code))
    uom = item.sales_uom or item.stock_uom

    # Listes de prix de vente attendues -> {nom: devise}
    selling_lists = {
        pl.name: pl.currency
        for pl in frappe.get_all(
            "Price List",
            filters={"selling": 1, "enabled": 1},
            fields=["name", "currency"],
        )
    }

    # Valeurs saisies indexées par liste de prix
    provided = {}
    for row in (prices or []):
        pl = (row.get("price_list") or "").strip()
        if pl:
            provided[pl] = row.get("rate")

    # Vérification : tous les prix de vente doivent être renseignés
    missing = [
        pl for pl in selling_lists
        if provided.get(pl) is None or str(provided.get(pl)).strip() == ""
    ]
    if missing:
        frappe.throw(
            _("Tous les prix de vente sont obligatoires. Manquant(s) : {0}").format(
                ", ".join(missing)
            )
        )

    updated, created = [], []
    for pl, currency in selling_lists.items():
        rate = flt(provided[pl])
        existing = frappe.db.get_value(
            "Item Price",
            {"item_code": item_code, "price_list": pl, "selling": 1},
            "name",
        )
        if existing:
            doc = frappe.get_doc("Item Price", existing)
            doc.price_list_rate = rate
            doc.save(ignore_permissions=True)
            updated.append(pl)
        else:
            doc = frappe.get_doc({
                "doctype": "Item Price",
                "item_code": item_code,
                "price_list": pl,
                "selling": 1,
                "currency": currency,
                "uom": uom,
                "price_list_rate": rate,
            })
            doc.insert(ignore_permissions=True)
            created.append(pl)

    frappe.db.commit()
    return {"updated": updated, "created": created}


@frappe.whitelist()
def scan_item_database():
    """
    Scanne tous les articles actifs et retourne ceux qui ont un problème :
      - synchronisés avec le site (custom_sync_avec_woocommerce=1) mais SANS image
      - vendables (is_sales_item=1) avec un prix de liste de VENTE manquant
      - taux de marge (sur prix de vente) < MARGE_MIN_PCT sur une liste de vente
        marge = (PV_HT - coût_HT) / PV_HT * 100
        PV_HT = price_list_rate (TTC) / (1 + TVA_article/100)
        coût_HT = valorisation pondérée du stock (repli : dernier prix d'achat)
    Retourne {count, problems:[{item_code, item_name, image, reasons:[...]}]}.
    Alimente le popup "Vérification base article" de la vue liste Item.
    """
    selling_lists = set(
        frappe.get_all("Price List", filters={"selling": 1, "enabled": 1}, pluck="name")
    )

    items = frappe.get_all(
        "Item",
        filters={"disabled": 0},
        fields=[
            "name", "item_name", "image", "last_purchase_rate",
            "custom_sync_avec_woocommerce", "is_sales_item",
        ],
        order_by="item_name asc",
    )

    # Prix de vente existants {article: {liste: taux_TTC}} (bulk)
    prices_by_item = {}
    if selling_lists:
        for p in frappe.get_all(
            "Item Price",
            filters={"selling": 1, "price_list": ["in", list(selling_lists)]},
            fields=["item_code", "price_list", "price_list_rate"],
        ):
            prices_by_item.setdefault(p.item_code, {})[p.price_list] = flt(p.price_list_rate)

    # Valorisation HT pondérée par le stock {article: coût_HT} (bulk Bin)
    val_acc = {}  # item -> [valeur_totale, qty_totale]
    for b in frappe.get_all(
        "Bin",
        filters={"actual_qty": [">", 0]},
        fields=["item_code", "actual_qty", "valuation_rate"],
    ):
        acc = val_acc.setdefault(b.item_code, [0.0, 0.0])
        acc[0] += flt(b.actual_qty) * flt(b.valuation_rate)
        acc[1] += flt(b.actual_qty)
    cost_by_item = {it: (v[0] / v[1]) for it, v in val_acc.items() if v[1]}

    # Taux de TVA par article via Item Tax Template (bulk)
    tpl_rate = {
        r.parent: flt(r.tax_rate)
        for r in frappe.get_all(
            "Item Tax Template Detail",
            fields=["parent", "tax_rate"],
        )
    }
    vat_by_item = {}
    for r in frappe.get_all(
        "Item Tax",
        filters={"parenttype": "Item"},
        fields=["parent", "item_tax_template"],
    ):
        vat_by_item.setdefault(r.parent, tpl_rate.get(r.item_tax_template, TVA_DEFAUT_PCT))

    problems = []
    for it in items:
        reasons = []

        if it.custom_sync_avec_woocommerce and not it.image:
            reasons.append(_("Synchronisé avec le site mais sans image"))

        if it.is_sales_item and selling_lists:
            item_prices = prices_by_item.get(it.name, {})

            missing = selling_lists - set(item_prices)
            if missing:
                reasons.append(
                    _("Prix de vente manquant : {0}").format(", ".join(sorted(missing)))
                )

            # Marge : coût HT (stock, sinon dernier prix d'achat)
            cost_ht = cost_by_item.get(it.name) or flt(it.last_purchase_rate)
            if cost_ht > 0:
                vat = vat_by_item.get(it.name, TVA_DEFAUT_PCT)
                faibles = []
                for pl, ttc in sorted(item_prices.items()):
                    pv_ht = flt(ttc) / (1 + vat / 100.0)
                    if pv_ht <= 0:
                        continue
                    # Taux de marge sur prix de vente : (PV_HT - coût_HT) / PV_HT * 100
                    marge = (pv_ht - cost_ht) / pv_ht * 100.0
                    if marge < MARGE_MIN_PCT:
                        faibles.append(f"{pl} ({marge:.0f}%)")
                if faibles:
                    reasons.append(
                        _("Marge < {0}% : {1}").format(
                            int(MARGE_MIN_PCT), ", ".join(faibles)
                        )
                    )

        if reasons:
            problems.append({
                "item_code": it.name,
                "item_name": it.item_name,
                "image": it.image,
                "reasons": reasons,
            })

    return {"count": len(problems), "problems": problems}
