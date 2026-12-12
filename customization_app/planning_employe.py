"""Écran « Ma journée » — le technicien mène ses interventions au bout, seul.

Demande 02/09/2026 : un bouton, par employé, qui montre les rendez-vous de sa
journée et lui permet de TOUT faire de là — voir ce qu'il doit poser, ouvrir
l'adresse dans Maps, appeler le client d'un doigt, saisir le bordereau Aramex,
et clôturer.

CE QUI N'EST PAS RÉÉCRIT. Les règles de clôture — photos avant/après par type,
position GPS, compte rendu, code superviseur — vivent dans `cloture_tache` et
n'ont pas de copie ici : cet écran les INTERROGE (`exigences`) et clôture par
un `save()` ordinaire, donc `verifier_photos_cloture` s'applique comme depuis
la fiche. Un écran qui contournerait ces contrôles serait une porte dérobée.

TROIS DÉCISIONS DE L'UTILISATEUR, LE 02/09/2026 :
  - l'écran est CELUI DE CHACUN : on l'ouvre sur sa propre journée, pour la
    finir. Ceux qui pilotent déjà tout le planning (magasin, direction) peuvent
    regarder la journée d'un autre ;
  - un appel passé depuis l'écran est TRACÉ, et l'écran demande son résultat :
    savoir qu'on a composé un numéro sans savoir si quelqu'un a décroché ne
    sert à rien ;
  - le numéro Aramex saisi doit CONCORDER avec la photo du bordereau, sinon il
    est refusé. C'est le choix explicite de l'utilisateur, la lecture d'image
    n'étant pas infaillible ; voir `verifier_bordereau` pour ce qui se passe
    quand la photo est illisible ou le service indisponible.
"""
from __future__ import annotations

import re

import frappe
from frappe import _
from frappe.utils import cint, getdate, now_datetime, nowdate

DOCTYPE_TACHE = "Tache de travail"

# Ceux qui voient la journée d'un AUTRE.
#
# ⚠️ MESURÉ, PAS SUPPOSÉ (02/09/2026). « Sales Manager », « Maintenance Manager »
# et « Gestionaire Activité » sont portés par les TECHNICIENS eux-mêmes — Jamel
# Aloui, Sadok Bouziri, Akram, Mohamed Hedi Chouchane les ont tous. Les mettre
# ici ouvrait la journée de chacun à tout le monde, l'inverse de ce qui est
# demandé. Seul « System Manager » sépare réellement la direction du terrain :
# personne d'autre ne l'a. Élargir cette liste, c'est rouvrir la brèche.
ROLES_SUPERVISION = ("System Manager",)

TYPE_LIVRAISON = "Livraison"

RESULTATS_APPEL = ("Répondu", "Sans réponse", "À rappeler")
PREFIXE_APPEL = "📞 Appel"


def _employe_de_l_utilisateur():
    return frappe.db.get_value("Employee", {"user_id": frappe.session.user}, "name")


def _est_sous_traitant(employe):
    try:
        from customization_app.sous_traitant import est_sous_traitant
        return est_sous_traitant(employe)
    except Exception:
        return False


def _supervise():
    return bool(set(frappe.get_roles()) & set(ROLES_SUPERVISION))


def _employe_demande(employe):
    """L'employé dont on a le droit de regarder la journée.

    Sans droit de supervision, la réponse est TOUJOURS soi-même — quel que soit
    ce que l'écran demande. Un employé ne lit pas la tournée de ses collègues.
    """
    mien = _employe_de_l_utilisateur()
    if employe and employe != mien and not _supervise():
        frappe.throw(_("Vous ne pouvez consulter que votre propre journée."),
                     frappe.PermissionError)
    cible = employe or mien
    if not cible and not _supervise():
        frappe.throw(_("Aucune fiche employé n'est rattachée à votre compte — "
                       "demandez au magasin de la lier."))
    # ⚠️ UN SUPERVISEUR SANS FICHE EMPLOYÉ N'EST PAS UNE ERREUR. Administrator et
    # la direction n'ont pas de journée à eux : lever ici affichait « journée
    # indisponible » sur un écran parfaitement sain (constaté 02/09/2026). On
    # rend None, l'écran propose la liste, et le System Manager choisit — il
    # peut voir et agir pour n'importe qui.
    return cible


def _numeros(brut):
    """Les numéros exploitables d'un champ texte, dédoublonnés et lisibles."""
    from customization_app.rappel_rdv import _numeros as extraire

    return extraire(brut)


def _articles(commande):
    """Ce qu'il y a à poser ou à livrer — avec la PHOTO et, pour une variante,
    sa configuration.

    Le technicien reconnaît un osmoseur à sa photo, pas à son code. Et quand
    l'article est une VARIANTE (335 en catalogue), c'est sa configuration qui
    dit ce qu'il doit poser : marque de membrane, nombre d'étages, mixage. Sans
    elle, deux variantes du même modèle sont indiscernables sur l'écran.

    Tout est chargé en DEUX requêtes pour la commande entière : une par ligne
    ferait vingt allers-retours sur un téléphone en 4G.
    """
    if not commande:
        return []
    lignes = frappe.get_all(
        "Sales Order Item", filters={"parent": commande},
        fields=["item_code", "item_name", "qty", "idx"],
        order_by="idx", limit_page_length=0)
    codes = [l.item_code for l in lignes if l.item_code]
    if not codes:
        return []
    articles = {i.name: i for i in frappe.get_all(
        "Item", filters={"name": ["in", codes]},
        fields=["name", "image", "variant_of"], limit_page_length=0)}
    attributs = {}
    for a in frappe.get_all(
            "Item Variant Attribute", filters={"parent": ["in", codes]},
            fields=["parent", "attribute", "attribute_value", "idx"],
            order_by="idx", limit_page_length=0):
        attributs.setdefault(a.parent, []).append(
            {"attribut": a.attribute, "valeur": a.attribute_value})
    out = []
    for l in lignes:
        i = articles.get(l.item_code) or {}
        out.append({
            "code": l.item_code,
            "article": l.item_name or l.item_code,
            "qte": l.qty,
            "image": i.get("image") or "",
            "variante": bool(i.get("variant_of")),
            "configuration": attributs.get(l.item_code, []),
        })
    return out


def _appels(tache):
    """Les appels déjà passés sur cette tâche, du plus récent au plus ancien."""
    out = []
    for c in frappe.get_all(
            "Comment",
            filters={"reference_doctype": DOCTYPE_TACHE, "reference_name": tache,
                     "comment_type": "Info", "content": ["like", "%" + PREFIXE_APPEL + "%"]},
            fields=["content", "creation", "owner"],
            order_by="creation desc", limit_page_length=20):
        texte = " ".join(re.sub(r"<[^>]+>", " ", c.content or "").split())
        # Le numéro est extrait pour être COMPTÉ par numéro : « appelé 3 fois »
        # devant un téléphone dit en un coup d'œil ce qu'un historique déroulé
        # oblige à reconstituer.
        numero = re.search(r"\bau\s+(\d[\d ]{5,})", texte)
        out.append({"quand": str(c.creation)[:16], "par": c.owner, "texte": texte,
                    "numero": re.sub(r"\D", "", numero.group(1)) if numero else ""})
    return out


# Le mode de paiement qui signifie « rien n'a été encaissé ». Il porte 68 % des
# lignes de dette du trimestre : le confondre avec un règlement fait annoncer
# « soldée » une commande dont l'argent est encore chez le client.
MODE_DETTE = "Dette non payée"


def _reglement(commande_infos, bordereau=""):
    """Ce qui a VRAIMENT été encaissé, et ce qui n'est qu'une dette.

    ⚠️ « PAYÉ » NE VEUT PAS DIRE « ENCAISSÉ ». Une commande peut porter un
    paiement de mode « Dette non payée » : la pièce existe, l'argent non. La
    carte annonçait « soldée » en vert sur 651 DT que personne n'avait touchés
    (constaté 02/09/2026).

    LA DETTE ARAMEX EST L'EXCEPTION (décision utilisateur) : le transporteur
    encaisse à la remise, il n'y a rien à réclamer sur place.

    ⚠️ MAIS SEULEMENT SI LE COLIS EST RÉELLEMENT PARTI. Une commande peut porter
    l'échéancier « Livraison Aramex » sans qu'aucun bordereau n'existe : le
    colis n'a pas voyagé, personne n'a rien encaissé, et c'est souvent NOTRE
    technicien qui se déplace — la tâche est alors une Installation. Le
    BORDEREAU est donc le discriminant, pas le compte seul (question posée le
    02/09/2026 ; le cas existe : Tache-08235, Installation sur WEB1-008367,
    406 DT sur le compte Aramex et aucun bordereau — l'écran annonçait
    « encaissé par Aramex » sur de l'argent que personne n'avait pris).

    Sur 120 jours : 29 livraisons avec bordereau (vraiment chez Aramex),
    5 livraisons sans, et 1 installation sans.
    """
    from customization_app.livraison_aramex import COMPTE_ARAMEX

    if not commande_infos:
        return None
    dette = dette_aramex = 0.0
    for p in commande_infos.get("paiements") or []:
        if (p.get("mode") or "") != MODE_DETTE:
            continue
        if (p.get("compte") or "") == COMPTE_ARAMEX and bordereau:
            dette_aramex += frappe.utils.flt(p.get("montant"))
        else:
            dette += frappe.utils.flt(p.get("montant"))
    total = frappe.utils.flt(commande_infos.get("total"))
    paye = frappe.utils.flt(commande_infos.get("total_paye"))
    return {
        "total": round(total, 3),
        "paye": round(paye, 3),
        "reste": round(total - paye, 3),
        # À encaisser sur place : la dette qui n'est pas celle d'Aramex.
        "dette": round(dette, 3),
        "dette_aramex": round(dette_aramex, 3),
        "paiements": commande_infos.get("paiements") or [],
    }


def _aramex(commande):
    """(concerné, bordereau connu) — la règle de l'écran Traitement, pas une copie."""
    if not commande:
        return False, ""
    from customization_app.traitement_commandes import aramex_des_commandes

    info = aramex_des_commandes([commande]).get(commande) or {}
    return bool(info.get("aramex")), info.get("bordereau") or ""


def _creation_api_possible(commande, cfg_creation):
    """Le bouton « Générer le bordereau » : commande soumise, création activée."""
    if not (commande and cfg_creation):
        return False
    # Brouillon compris : le colis part souvent avant la validation de la commande web.
    return cint(frappe.db.get_value("Sales Order", commande, "docstatus")) < 2


def _colis_aramex(bordereau):
    """Ce que le suivi sait du colis (étiquette, manifeste, nombre de pièces) — pour la carte
    et pour le PDF des étiquettes, qui en imprime une par pièce."""
    if not bordereau:
        return {}
    from customization_app.livraison_aramex import DOCTYPE_SUIVI

    return frappe.db.get_value(DOCTYPE_SUIVI, bordereau, ["etiquette_url", "manifeste", "pieces"],
                               as_dict=True) or {}


def _a_manifester(lignes) -> list:
    """Les bordereaux des livraisons Aramex FAITES de la journée, pas encore sur un
    manifeste : ce que le bouton « Générer le manifeste » va lister."""
    return [l["bordereau"] for l in lignes
            if l.get("aramex") and l.get("bordereau") and l.get("statut") == "Completed"
            and not (l.get("colis") or {}).get("manifeste")]


def _alerte_du_jour(t, jour, employe):
    """Nouvelle / modifiée depuis le départ du matin — seulement pour une tâche encore à faire."""
    if t.status != "Open":
        return None
    try:
        from customization_app import tache_changement as TC

        marque = (TC.lire(frappe.db.get_value(DOCTYPE_TACHE, t.name, TC.CHAMP))
                  if frappe.db.has_column(DOCTYPE_TACHE, TC.CHAMP) else {})
        avant = (marque.get("employe") or {}).get("avant")
        noms = {avant: frappe.db.get_value("Employee", avant, "employee_name")} if avant else {}
        return TC.alerte(jour, t.creation, marque, employe, noms)
    except Exception:
        return None


# Heure fixe (23/11/2026 : « lorsque l'heure est fixe, bien la signaler au technicien ») : la case « Heure fixe » de la
# tâche = une heure promise au client (prise de rendez-vous, ou cochée à la main). La carte la montre dans une
# pastille pleine, un rappel en haut de la journée la liste, et la pastille passe au rouge HEURE_FIXE_AVANT minutes
# avant, puis compte le retard tant que la tâche n'est pas clôturée (règle d'affichage : ma_journee.js).
CHAMP_HEURE_FIXE = "custom_tournee_fixe"
HEURE_FIXE_AVANT = 30


def minutes_du_jour(quand) -> int | None:
    """Minutes depuis minuit d'une date-heure (ou de son texte « AAAA-MM-JJ HH:MM:SS »), None sans heure."""
    texte = str(quand or "")[11:16]
    if len(texte) != 5 or texte[2] != ":":
        return None
    return int(texte[:2]) * 60 + int(texte[3:])


@frappe.whitelist()
def ma_journee(date=None, employe=None):
    """Les interventions de la journée, avec tout ce qu'il faut pour les mener."""
    from customization_app import cloture_tache as C

    from customization_app import renfort as RF

    cible = _employe_demande(employe)
    jour = getdate(date or nowdate())
    # 08/12/2026 : aussi les tâches où il est EN RENFORT d'un autre technicien.
    en_renfort = RF.taches_en_renfort(cible, "%s 00:00:00" % jour, "%s 23:59:59" % jour) if cible else []
    taches = [] if not cible else frappe.get_all(
        DOCTYPE_TACHE,
        # Les tâches ANNULÉES ne remontent pas (demande 02/09/2026) : elles
        # n'appellent aucune action et allongent une liste qu'on parcourt au
        # pouce, entre deux interventions.
        filters={"starts_on": ["between", ["%s 00:00:00" % jour, "%s 23:59:59" % jour]]},
        or_filters=[["custom_choix_du_staff", "=", cible], ["name", "in", en_renfort or [""]]],
        fields=["name", "status", "raison_annulation", "machine_reparation", "custom_choix_du_staff",
                "custom_type_dintervention", "starts_on", "ends_on", "creation",
                "custom_client", "nom_client", "tel", "details_adresse", "google_map",
                "secteur", "commande_client", "subject", "rapport_visite",
                "dispense_photos", "dans_local",
                "liste_photos_avant", "liste_photos_apres"]
               + ([CHAMP_HEURE_FIXE] if frappe.db.has_column(DOCTYPE_TACHE, CHAMP_HEURE_FIXE) else []),
        order_by="starts_on asc", limit_page_length=0)

    # Une annulée ne remonte pas — sauf celle pendant laquelle le technicien est reparti avec la machine (23/11/2026) :
    # ce n'est pas une annulation ordinaire, la carte dit où en est le dossier de réparation.
    reprises, etapes = _reprises_et_etapes(taches)
    # 🤝 L'équipe de chaque tâche (08/12/2026) : « en renfort avec Sadok » / « avec Jamel en renfort ».
    equipes = RF.renforts_des_taches([t.name for t in taches])
    noms_equipe = RF.noms([e for l in equipes.values() for e in l] + [t.custom_choix_du_staff for t in taches if t.name in equipes])
    taches = [t for t in taches if t.status != "Cancelled" or t.name in reprises]
    sous_traitant = _est_sous_traitant(cible)

    try:
        from customization_app import aramex_api
        cfg_creation = aramex_api.creation_active()
    except Exception:
        cfg_creation = False

    # 🎁 Bons de réduction (04/12/2026) : le technicien le sait en arrivant chez le client, avant d'ouvrir la commande.
    try:
        from customization_app import bons_reduction as BR
        from customization_app.sous_traitant import MAIN_OEUVRE

        bons = BR.bons_pour_journee([t.custom_client for t in taches], [t.commande_client for t in taches])
    except Exception:
        BR, MAIN_OEUVRE, bons = None, {}, {}            # un bon ne doit jamais empêcher d'AFFICHER la journée

    # 🏷 Badge Paiement du client (05/12/2026, badges_client) : le technicien sait en arrivant s'il y a de l'argent dû.
    try:
        from customization_app import badges_client as BC

        paiements = BC.paiement_des_clients([t.custom_client for t in taches])
    except Exception:
        paiements = {}                                  # un badge ne doit jamais empêcher d'AFFICHER la journée

    # 🎓 Formation, ou construction où il vient apprendre (12/12/2026) : la carte lui demande ce qu'il a appris.
    try:
        from customization_app import formations as FO

        apprentissages = FO.pour_ma_journee([t.name for t in taches], cible)
        appris_en_attente = FO.en_attente(cible)
    except Exception:
        apprentissages, appris_en_attente = {}, []     # ne doit jamais empêcher d'AFFICHER la journée

    lignes = []
    for t in taches:
        aramex, bordereau = _aramex(t.commande_client)
        # ⚠️ LA RÈGLE ARAMEX NE VAUT QUE POUR UNE LIVRAISON (décision
        # utilisateur 02/09/2026). L'échéancier « Livraison Aramex » est posé
        # AUTOMATIQUEMENT à la création d'une commande web ; quand celle-ci
        # devient finalement une Installation, il ne décrit plus rien — notre
        # technicien se déplace, aucun colis ne part, et l'argent est à
        # encaisser sur place comme n'importe quelle dette.
        if t.custom_type_dintervention != TYPE_LIVRAISON:
            aramex, bordereau = False, ""
        try:
            exig = C.exigences(t.name)
        except Exception:
            # L'état de clôture ne doit jamais empêcher d'AFFICHER la journée.
            exig = {}
        lignes.append({
            "tache": t.name,
            "statut": t.status,
            # Créée, confiée ou modifiée le jour même après 8h30 : la carte le signale (tache_changement).
            "alerte": _alerte_du_jour(t, jour, cible),
            "type": t.custom_type_dintervention,
            "debut": str(t.starts_on)[11:16] if t.starts_on else "",
            "fin": str(t.ends_on)[11:16] if t.ends_on else "",
            # Heure promise au client : pastille pleine sur la carte, rappel en haut, alerte quand l'heure approche.
            "heure_fixe": bool(cint(t.get(CHAMP_HEURE_FIXE))) and bool(t.starts_on),
            "debut_min": minutes_du_jour(t.starts_on),
            "client": t.nom_client or t.custom_client,
            "client_id": t.custom_client,
            "equipe": ({"chef": noms_equipe.get(t.custom_choix_du_staff) or t.custom_choix_du_staff, "moi_chef": t.custom_choix_du_staff == cible,
                        "renforts": [noms_equipe.get(e) or e for e in equipes[t.name] if e != cible]}
                       if t.name in equipes else None),
            "bon": BR.pastille_carte(t.status, MAIN_OEUVRE.get(t.custom_type_dintervention or ""), t.custom_client,
                                     t.commande_client, bons) if BR else None,
            "paiement": paiements.get(t.custom_client),
            "telephones": _numeros(t.tel),
            "adresse": (t.details_adresse or "").replace("\n", ", "),
            "google_map": t.google_map or "",
            "secteur": t.secteur or "",
            "commande": t.commande_client,
            "articles": _articles(t.commande_client),
            "note": t.subject or "",
            "rapport": t.rapport_visite or "",
            "aramex": aramex,
            "bordereau": bordereau,
            # Le bordereau se DEMANDE à Aramex depuis la carte (API) quand il manque.
            "creation_api": bool(aramex and not bordereau
                                 and _creation_api_possible(t.commande_client, cfg_creation)),
            "etiquette": (frappe.db.get_value("Sales Order", t.commande_client,
                                              "custom_etiquette_aramex") or "")
                         if (aramex and bordereau) else "",
            "colis": _colis_aramex(bordereau) if aramex else {},
            "appels": _appels(t.name),
            # Les photos prises pendant l'intervention : une fois la tâche
            # terminée, elles sont la seule preuve visible de ce qui a été fait
            # — les afficher sur la carte évite d'ouvrir la fiche pour vérifier.
            "photos": _photos_de(t),
            "reglement": _reglement((exig or {}).get("commande_infos"), bordereau),
            "exigences": exig,
            # Machine reprise à l'atelier pendant cette intervention : {dossier, statut, etat}.
            "reprise": reprises.get(t.name),
            # Le bouton « Machine reprise » : seulement là où une machine peut être reprise.
            "reprise_possible": _reprise_possible(t, sous_traitant),
            # Vérification de stock que porte la tâche : elle se termine toute seule à l'accord des deux.
            "verification": etapes.get(t.name),
            # Il vient apprendre sur cette tâche : {apprenant, appris} — sinon None.
            "apprentissage": apprentissages.get(t.name),
        })

    return {
        "jour": str(jour),
        # L'heure du serveur (celle du site), seulement pour aujourd'hui : l'alerte « heure fixe » ne dépend pas de
        # l'horloge du téléphone. Un autre jour : pas d'alerte.
        "maintenant_min": minutes_du_jour(now_datetime()) if jour == getdate(nowdate()) else None,
        "heure_fixe_avant": HEURE_FIXE_AVANT,
        # Formations et constructions déjà commencées où il n'a pas encore noté ce qu'il a appris.
        "appris_en_attente": appris_en_attente,
        "employe": cible,
        # Sous-traitant : l'écran remplace « Clôturer » par la clôture mobile (articles + règlement)
        # et ajoute « Mon stock ».
        "sous_traitant": _est_sous_traitant(cible),
        "employe_nom": (frappe.db.get_value("Employee", cible, "employee_name") or cible)
                       if cible else "",
        "sans_employe": not cible,
        "supervise": _supervise(),
        "employes": ([{"nom": e.name, "libelle": e.employee_name}
                      for e in frappe.get_all("Employee", filters={"status": "Active"},
                                              fields=["name", "employee_name"],
                                              order_by="employee_name")]
                     if _supervise() else []),
        "lignes": lignes,
        "resultats_appel": list(RESULTATS_APPEL),
        # Le manifeste de la journée : les livraisons Aramex faites, pas encore manifestées.
        "a_manifester": _a_manifester(lignes),
        # Les boutons Aramex de la barre (BL, étiquettes, manifeste) n'apparaissent que si
        # la journée compte au moins une livraison Aramex.
        "nb_aramex": sum(1 for l in lignes if l.get("aramex") and l.get("type") == TYPE_LIVRAISON),
        # Les transferts du Magasin vers SON stock qu'il doit confirmer (page Stock, double validation) :
        # ceux de l'utilisateur connecté seulement — un superviseur ne valide pas à la place d'un autre.
        "transferts_a_valider": _transferts_a_valider(cible),
        # Les vérifications de stock qui attendent SON geste (accepter, recompter, valider pour un responsable) :
        # jusqu'ici, seul un badge gris dans la carte de la tâche — et seulement le jour de la tâche — le disait.
        "verifications_a_traiter": _verifications_a_traiter(cible),
        # Les machines qu'il a reprises chez un client et qui ne sont pas encore réceptionnées au magasin : sa
        # caisse ne se compte pas tant qu'il en reste (caisse_cloture._machines_a_receptionner).
        "machines_a_receptionner": _machines_a_receptionner(cible),
        # Caisse : caisses à collecter (responsable / délégué), remises contestées, passations — pour MOI.
        "caisse_collecte": _caisse_collecte(),
    }


def _caisse_collecte():
    try:
        from customization_app.caisse_collecte import resume
        return resume(frappe.session.user)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "ma_journee: caisse collecte")
        return None


def _transferts_a_valider(employe):
    try:
        from customization_app.stock_entrepots import _mon_employe, transferts_a_valider
        mien = _mon_employe()
        if not employe or not mien or mien.name != employe:
            return []
        # Seulement ceux où c'est à LUI de répondre (double validation : au tour de l'employé du véhicule).
        return [{"name": t["name"], "de": t["de"], "vers": t["vers"], "par": t["par"], "quand": t["quand"],
                 "articles": len(t["lignes"]), "unites": sum(l["qte"] for l in t["lignes"])}
                for t in transferts_a_valider() if t.get("employe") == employe and t.get("a_moi")]
    except Exception:
        frappe.log_error(frappe.get_traceback(), "ma_journee: transferts à valider")
        return []


def _verifications_a_traiter(employe):
    """Comme les transferts : seulement sur SA journée (le 24/11/2026, Radhouan Sifi n'a vu ni l'acceptation
    demandée par Hedi, ni le renvoi de 2 articles à recompter — rien en haut de Ma journée)."""
    try:
        from customization_app.stock_entrepots import _mon_employe, verifications_a_traiter
        mien = _mon_employe()
        if not employe or not mien or mien.name != employe:
            return []
        return [{"name": v["name"], "libelle": v["libelle"], "geste": v["geste"], "texte": v["texte"]}
                for v in verifications_a_traiter()]
    except Exception:
        frappe.log_error(frappe.get_traceback(), "ma_journee: vérifications à traiter")
        return []


def _tache_livraison(tache):
    doc = _ma_tache(tache)
    if not doc.commande_client:
        frappe.throw(_("Cette intervention n'a pas de commande liée."))
    if doc.custom_type_dintervention != TYPE_LIVRAISON:
        frappe.throw(_("Le bordereau Aramex ne se génère que pour une Livraison."))
    return doc


@frappe.whitelist()
def preparer_bordereau(tache):
    """L'appel à blanc du dialogue (destinataire, ville Aramex, reste à payer, poids) pour la
    commande de CETTE livraison — le droit se lit sur la tâche."""
    doc = _tache_livraison(tache)
    from customization_app import aramex_api
    from customization_app.aramex_expedition import _commande, _preparer

    return _preparer(_commande(doc.commande_client), aramex_api.config())


@frappe.whitelist()
def generer_bordereau(tache, destinataire=None, colis=None, poser_paiement=1):
    """Demande le bordereau à Aramex pour la commande de CETTE livraison (API), depuis la
    carte de « Ma journée » : le MÊME dialogue que sur la fiche commande, relu par le
    technicien. Le droit se lit sur la tâche : c'est lui qui tient le colis."""
    doc = _tache_livraison(tache)
    from customization_app.aramex_expedition import _creer

    res = _creer(doc.commande_client, destinataire=destinataire, colis=colis,
                 poser_paiement=poser_paiement,
                 origine=_("depuis Ma journée, {0}").format(tache))
    frappe.get_doc({
        "doctype": "Comment", "comment_type": "Info",
        "reference_doctype": DOCTYPE_TACHE, "reference_name": doc.name,
        "content": _("📦 Bordereau Aramex {0} généré par l'API — contre-remboursement {1} TND{2}")
        .format(res["bordereau"], res.get("cod"),
                (", " + _("étiquette attachée à la commande")) if res.get("etiquette") else ""),
    }).insert(ignore_permissions=True)
    frappe.db.commit()
    return res


@frappe.whitelist()
def manifeste_du_jour(date=None, employe=None):
    """Génère le manifeste des livraisons Aramex FAITES ce jour par cet employé (bordereaux
    pas encore manifestés). -> {name, bordereaux} ; {name: None} s'il n'y a rien."""
    m = ma_journee(date, employe)
    bordereaux = m.get("a_manifester") or []
    if not bordereaux:
        return {"name": None, "bordereaux": []}
    from customization_app.aramex_manifeste import generer

    res = generer(bordereaux)
    return {"name": res["name"], "bordereaux": bordereaux}


def _machines_a_receptionner(employe):
    try:
        from customization_app import reparation_osmoseur as RO
        nom = frappe.db.get_value("Employee", employe, "employee_name") if employe else None
        if not nom:
            return []
        return [{"machine": m.machine, "client": m.client or "", "reprise_le": str(m.reprise_le or "")[:16]}
                for m in RO.machines_a_receptionner(nom)]
    except Exception:
        frappe.log_error(frappe.get_traceback(), "ma_journee : machines à réceptionner")
        return []


def _reprises_et_etapes(taches):
    """Ce que deux autres outils savent des tâches de la journée : ({tâche: dossier de réparation né d'une reprise},
    {tâche: étape de sa vérification de stock}). Jamais bloquant pour l'affichage de la journée."""
    reprises, etapes = {}, {}
    try:
        from customization_app import reparation_osmoseur as RO
        annulees = [t.name for t in taches if t.status == "Cancelled" and t.get("raison_annulation") == RO.RAISON_REPRISE]
        reprises = RO.reprises_des_taches(annulees)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "ma_journee : machines reprises")
    try:
        from customization_app import stock_entrepots as S
        etapes = S.etapes_des_taches([t.name for t in taches if t.status == "Open"])
    except Exception:
        frappe.log_error(frappe.get_traceback(), "ma_journee : vérifications de stock")
    return reprises, etapes


def _reprise_possible(t, sous_traitant) -> bool:
    try:
        from customization_app import reparation_osmoseur as RO
        return RO.refus_reprise(t, sous_traitant=sous_traitant) is None
    except Exception:
        return False


def _ma_tache(tache):
    """La tâche doit être la sienne — ou l'utilisateur doit superviser."""
    from customization_app import renfort

    doc = frappe.get_doc(DOCTYPE_TACHE, tache)
    # le chef ou un technicien en renfort (08/12/2026)
    if not renfort.est_de_l_equipe(doc, _employe_de_l_utilisateur()) and not _supervise():
        frappe.throw(_("Cette intervention ne vous est pas affectée."),
                     frappe.PermissionError)
    return doc


@frappe.whitelist()
def tracer_appel(tache, numero, resultat=None):
    """Note qu'un appel a été passé.

    ⚠️ LE RÉSULTAT EST FACULTATIF (décision 02/09/2026, après usage). Demander
    « alors, ça a répondu ? » au retour d'appel s'interposait entre le
    technicien et son geste : le clic doit APPELER, un point. Ce qui reste, et
    qui suffit à décider, c'est le NOMBRE d'appels passés à ce numéro — « pas
    encore essayé » contre « essayé trois fois ».

    Le résultat reste accepté pour qui voudrait le renseigner ailleurs ; il est
    alors validé, parce qu'une valeur libre rendrait l'historique illisible.
    """
    doc = _ma_tache(tache)
    if resultat and resultat not in RESULTATS_APPEL:
        frappe.throw(_("Résultat d'appel inconnu."))
    numero = (numero or "").strip()[:20]
    frappe.get_doc({
        "doctype": "Comment", "comment_type": "Info",
        "reference_doctype": DOCTYPE_TACHE, "reference_name": doc.name,
        "content": (_("{0} au {1} — {2}").format(PREFIXE_APPEL, numero, resultat)
                    if resultat else _("{0} au {1}").format(PREFIXE_APPEL, numero)),
    }).insert(ignore_permissions=True)
    frappe.db.commit()
    return {"appels": _appels(doc.name)}


# ------------------------------------------------- bordereau Aramex vs photo


def _photos_de(doc):
    """Les URL des photos de clôture de la tâche (avant + après).

    `doc` peut être un document Frappe comme une ligne de `get_all` : l'écran
    lit les mêmes photos que la vérification du bordereau, il n'y a aucune
    raison d'en avoir deux lectures.
    """
    from customization_app import cloture_tache as C

    urls = []
    for champ in C.CHAMPS.values():
        for ligne in ((doc.get(champ) if hasattr(doc, "get") else None) or "").split("\n"):
            # Le format posé par `enregistrer_photo` est « 📁 "url" » ; le repli
            # couvre une URL nue, PRIVÉE comprise — les photos de clôture le sont.
            trouve = (re.search(r'"([^"]+)"', ligne)
                      or re.search(r"(/(?:private/)?files/\S+)", ligne))
            if trouve:
                urls.append(trouve.group(1))
    return urls


def _lire_numero_sur_photo(url):
    """Le numéro de bordereau lu sur UNE photo. -> str, ou "" si illisible.

    On ne demande pas au modèle de juger la concordance : il rend ce qu'il LIT,
    la comparaison se fait ici. Un modèle à qui l'on demande « est-ce bien
    51330112912 ? » a tendance à dire oui.
    """
    from bank_retenue_sync.ai.invoice_extract import _get_client_model_temp

    import base64

    # Par le DocType File : c'est le seul chemin qui sache lire un fichier PRIVÉ
    # (les photos de clôture le sont) et qui résiste à un déplacement du dossier.
    nom = frappe.db.get_value("File", {"file_url": url}, "name")
    if not nom:
        return ""
    contenu = frappe.get_doc("File", nom).get_content()
    if not contenu:
        return ""

    client, model, _t = _get_client_model_temp()
    res = client.responses.create(
        model=model,
        instructions=(
            "Tu lis la photo d'un bordereau de transport ARAMEX en Tunisie. "
            "Rends STRICTEMENT en JSON : {\"numero\": <le numéro de suivi du "
            "colis, uniquement des chiffres, tel qu'imprimé ; null si tu ne le "
            "vois pas>}. Le numéro de suivi Aramex compte 10 à 12 chiffres et "
            "figure sous le code-barres. Ne rends jamais un numéro de téléphone, "
            "un montant, ni une date."),
        input=[{"role": "user", "content": [
            {"type": "input_image",
             "image_url": "data:image/jpeg;base64,%s" % base64.b64encode(contenu).decode()}]}],
    )
    try:
        lu = frappe.parse_json(res.output_text or "{}").get("numero")
    except Exception:
        lu = None
    return re.sub(r"\D", "", str(lu or ""))


@frappe.whitelist()
def verifier_bordereau(tache, numero):
    """Écrit le bordereau SUR LA COMMANDE, puis le confronte à la photo.

    ⚠️ ON ENREGISTRE D'ABORD (décision utilisateur 02/09/2026, après essai sur
    le terrain). La première version REFUSAIT le numéro tant qu'aucune photo ne
    le confirmait : le technicien tenait son colis, tapait le numéro, et se
    voyait renvoyer un message au lieu d'un enregistrement. Le geste principal
    — inscrire le bordereau sur la commande — ne doit dépendre de rien.

    LA VÉRIFICATION RESTE, MAIS EN SECOND. S'il y a une photo, le numéro y est
    relu et tout désaccord est SIGNALÉ — le numéro reste enregistré, c'est
    l'humain qui tranche. Sans photo, ou si la lecture échoue, on le dit
    simplement : un service d'analyse indisponible ne doit pas empêcher un colis
    de partir.
    """
    doc = _ma_tache(tache)
    saisi = re.sub(r"\D", "", numero or "")
    if not saisi:
        frappe.throw(_("Saisissez le numéro de bordereau."))
    if not doc.commande_client:
        frappe.throw(_("Cette intervention n'a pas de commande liée."))

    photos = _photos_de(doc)
    if not photos:
        return _enregistrer_bordereau(
            doc, saisi, "saisi à la main, aucune photo à confronter",
            avertissement=_("Numéro enregistré. Aucune photo sur l'intervention : "
                            "il n'a pas pu être vérifié — pensez à photographier "
                            "le bordereau avant de clôturer."))

    lus = []
    for url in photos:
        try:
            lu = _lire_numero_sur_photo(url)
        except Exception as e:
            frappe.log_error(frappe.get_traceback(), "Lecture bordereau %s" % doc.name[:50])
            return _enregistrer_bordereau(
                doc, saisi, "NON VÉRIFIÉ — lecture de la photo indisponible (%s)"
                            % str(e)[:100],
                avertissement=_("Numéro enregistré SANS vérification : la lecture "
                                "de la photo est indisponible."))
        if lu:
            lus.append(lu)
            if lu == saisi:
                return _enregistrer_bordereau(doc, saisi, "lu sur la photo")

    if not lus:
        return _enregistrer_bordereau(
            doc, saisi, "aucun numéro lisible sur les photos",
            avertissement=_("Numéro enregistré, mais aucun numéro n'a pu être lu "
                            "sur les photos — vérifiez qu'elles montrent bien le "
                            "bordereau, à plat et net."))
    return _enregistrer_bordereau(
        doc, saisi, "DÉSACCORD avec la photo (%s)" % ", ".join(lus),
        avertissement=_("⚠️ Numéro enregistré, mais il ne correspond pas à la "
                        "photo : on y lit {0}. Corrigez la saisie si c'est une "
                        "erreur.").format(", ".join(lus)))


# Ce que la création d'une commande web laisse dans la case du numéro : des
# bouchons, pas des numéros. On a le droit de les remplacer ; un vrai numéro,
# jamais.
BOUCHONS = ("", "x", "xx", "xxx", "xxxx", "xxxxx", "0", "00", "000", "0000", "00000")


def _bouchon(valeur):
    v = (valeur or "").strip().lower()
    return v in BOUCHONS


def _poser_sur_echeancier(commande, numero):
    """Écrit aussi le bordereau dans l'ÉCHÉANCIER de la commande. -> nb de lignes.

    ⚠️ C'EST LÀ QUE LE RESTE DE L'APP LE LIT. Le champ
    `Payment Schedule.custom__n_chèque__transaction` est celui que l'ancien
    rappel du soir consultait pour annoncer le numéro de suivi au client, et
    celui qu'on voit sur la fiche commande. Ne remplir que
    `custom_bordereau_aramex` laissait « xxxxx » sur l'échéancier —
    le colis paraissait sans numéro là où l'utilisateur regarde (constaté
    02/09/2026 sur WEB1-008369).

    ⚠️ ON N'ÉCRASE QUE LES BOUCHONS. « xxxxx », « 0000 », vide : ce sont les
    marques laissées à la création de la commande web. Un numéro déjà saisi —
    par le magasin ou par un encaissement Aramex — est une donnée, et on ne la
    remplace pas en silence.
    """
    poses = 0
    for ligne in frappe.get_all(
            "Payment Schedule", filters={"parent": commande, "parenttype": "Sales Order"},
            fields=["name", "custom__n_chèque__transaction"], limit_page_length=0):
        if not _bouchon(ligne.get("custom__n_chèque__transaction")):
            continue
        frappe.db.set_value("Payment Schedule", ligne["name"],
                            "custom__n_chèque__transaction", numero,
                            update_modified=False)
        poses += 1
    return poses


def _enregistrer_bordereau(doc, numero, comment, avertissement=None):
    """Pose le bordereau SUR LA COMMANDE — là où toute l'app le lit."""
    frappe.db.set_value("Sales Order", doc.commande_client,
                        "custom_bordereau_aramex", numero)
    poses = _poser_sur_echeancier(doc.commande_client, numero)
    if poses:
        comment += " · %d ligne(s) d'échéancier renseignée(s)" % poses
    frappe.get_doc({
        "doctype": "Comment", "comment_type": "Info",
        "reference_doctype": DOCTYPE_TACHE, "reference_name": doc.name,
        "content": _("📦 Bordereau Aramex {0} enregistré — {1}").format(numero, comment),
    }).insert(ignore_permissions=True)
    frappe.db.commit()
    return {"bordereau": numero, "avertissement": avertissement}


# ------------------------------------------------------------------ clôture


@frappe.whitelist()
def cloturer(tache, rapport_visite=None):
    """Termine l'intervention depuis l'écran, sous LES MÊMES règles que la fiche.

    Aucun `ignore_permissions` : le passage à « Completed » déclenche
    `verifier_photos_cloture`, qui refuse si les photos, la position ou le
    compte rendu manquent. L'écran n'a aucun pouvoir que la fiche n'ait pas.
    """
    doc = _ma_tache(tache)
    if doc.status == "Completed":
        return {"tache": doc.name, "statut": doc.status, "deja": True}
    if rapport_visite:
        doc.rapport_visite = rapport_visite
    doc.status = "Completed"
    doc.save()
    frappe.db.commit()
    return {"tache": doc.name, "statut": doc.status}
