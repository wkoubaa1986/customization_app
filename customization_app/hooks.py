import os as _os

app_name = "customization_app"
app_title = "Customize erpnext"


def _js(nom):
    """
    Chemin d'un JS du Desk suffixé de la date de modification du fichier.

    Frappe ne versionne que les fichiers `.bundle.js` (via assets.json) ; les
    chemins simples déclarés dans app_include_js sont servis tels quels, avec
    un Cache-Control de 12 h. Sans ce suffixe, toute correction JS reste
    invisible pour les navigateurs jusqu'à expiration du cache — y compris
    après un déploiement en production.
    """
    chemin = f"/assets/customization_app/js/{nom}"
    try:
        mtime = int(_os.path.getmtime(_os.path.join(_os.path.dirname(__file__), "public", "js", nom)))
    except OSError:
        return chemin
    return f"{chemin}?v={mtime}"
app_publisher = "Wassim"
app_description = "This app aloow to change same functionalities in erpnext"
app_email = "koubaawassim@gmail.com"
app_license = "mit"

# Apps
# ------------------

# required_apps = []

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "customization_app",
# 		"logo": "/assets/customization_app/logo.png",
# 		"title": "Customize erpnext",
# 		"route": "/customization_app",
# 		"has_permission": "customization_app.api.permission.has_app_permission"
# 	}
# ]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/customization_app/css/customization_app.css"
# app_include_js = "/assets/customization_app/js/customization_app.js"

# include js, css files in header of web template
# web_include_css = "/assets/customization_app/css/customization_app.css"
# web_include_js = "/assets/customization_app/js/customization_app.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "customization_app/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# pos_auto_customer is now loaded via app_include_js above
# page_js = {"point-of-sale": "public/js/pos_auto_customer.js"}

# include js in doctype views
# doctype_js does not work for Custom DocTypes stored in DB — use app_include_js instead
# app_include_js = [

# ]
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "customization_app/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "customization_app.utils.jinja_methods",
# 	"filters": "customization_app.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "customization_app.install.before_install"
# after_install = "customization_app.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "customization_app.uninstall.before_uninstall"
# after_uninstall = "customization_app.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "customization_app.utils.before_app_install"
# after_app_install = "customization_app.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "customization_app.utils.before_app_uninstall"
# after_app_uninstall = "customization_app.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "customization_app.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# Suivi d'activité : chaque employé ne voit QUE ses activités (liste, rapports, API, pièces
# jointes), les responsables tout. ⚠️ Une seule affectation de chaque dict dans ce fichier.
permission_query_conditions = {
    "Conteneur Import Pilotage": "customization_app.pilotage_import_sources.permission_query_conditions",
    "Arrivage Import Pilotage": "customization_app.pilotage_import_sources.permission_query_conditions",
    "Activite Employe": "customization_app.suivi_activite.permission_query_conditions",
    # Sous-traitants : chacun ne lit que SES tâches, SES vérifications de stock et SES clôtures de caisse
    # (sous_traitant.py). Commandes et BL restent lisibles en entier : il a besoin de l'historique (31/10/2026).
    "Tache de travail": "customization_app.sous_traitant.permission_query_conditions_tache",
    "Verification Stock": "customization_app.sous_traitant.permission_query_conditions_verification",
    "Cloture Caisse": "customization_app.sous_traitant.permission_query_conditions_cloture_caisse",
    # Le compte partenaire (Economiq) ne liste que ses clients ; les employés les voient tous (21/12/2026).
    "Customer": "customization_app.partenaire_clients.permission_query_conditions_client",
    # Paie (24/11/2026) : chacun ne lit QUE sa fiche validée ; « Responsable paie » voit tout (paie.py). Les
    # User Permission sur Employee (posées pour les tâches) n'ouvrent plus la paie d'un collègue.
    "Salary Slip": "customization_app.paie.pqc_fiche",
    "Salary Structure Assignment": "customization_app.paie.pqc_reserve",
    "Additional Salary": "customization_app.paie.pqc_reserve",
    "Payroll Entry": "customization_app.paie.pqc_reserve",
}
has_permission = {
    "Garantie Produit": "customization_app.garanties.permission_document",
    "Conteneur Import Pilotage": "customization_app.pilotage_import_sources.has_permission",
    "Arrivage Import Pilotage": "customization_app.pilotage_import_sources.has_permission",
    "Activite Employe": "customization_app.suivi_activite.has_permission",
    "Tache de travail": "customization_app.sous_traitant.has_permission_tache",
    "Verification Stock": "customization_app.sous_traitant.has_permission_verification",
    "Cloture Caisse": "customization_app.sous_traitant.has_permission_cloture_caisse",
    "Salary Slip": "customization_app.paie.hp_fiche",
    "Salary Structure Assignment": "customization_app.paie.hp_reserve",
    "Additional Salary": "customization_app.paie.hp_reserve",
    "Payroll Entry": "customization_app.paie.hp_reserve",
}

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

doc_events = {
    # Gouvernorat / ville / secteur : les champs de la fiche et les champs standard restent alignés, quel que soit
    # le chemin de création (adresse_sectorisation) — AVANT le géocodage, qui compare la ville à l'ancienne.
    "Address": {"validate": ["customization_app.adresse_sectorisation.valider",
                             "customization_app.geocodage_adresses.adresse_modifiee"]},
    # Prix des ensembles : quand un composant change de prix, l'ensemble suit SI le réglage de la page Analyse
    # Articles le demande (« Config Analyse Articles », recalcul automatique). Jamais bloquant.
    # Main d'œuvre et livraison (prix_services, 03/12/2026) : un seul prix, celui de « Vente standard », recopié dans
    # les autres listes ; un autre prix ailleurs, un prix client ou une promotion sur ces articles sont refusés.
    "Item Price": {"validate": "customization_app.prix_services.verifier_prix",
                   "after_insert": "customization_app.analyse_articles.prix_change",
                   "on_update": ["customization_app.analyse_articles.prix_change",
                                 "customization_app.prix_services.recopier"]},
    "Pricing Rule": {"validate": "customization_app.prix_services.verifier_promotion"},
    # Domicile des employés : la fiche Employé et « Points de départ particuliers » (Config Optimisation Tournees) sont
    # une seule valeur, synchronisée dans les deux sens. Voir domicile_employe.py.
    "Employee": {"on_update": ["customization_app.domicile_employe.depuis_employe",
                               # La couleur de la fiche change : ses tâches ouvertes la prennent tout de suite (22/11/2026).
                               "customization_app.couleur_employe.apres_fiche",
                               # Onglet « Paie » : affectation de salaire HRMS + génération des fiches (paie.py).
                               "customization_app.paie.employe_on_update"],
                 # Départ d'un employé : « Left » sans le bouton de la fiche est refusé tant qu'il reste des
                 # rendez-vous, des réglages ou du stock à son nom (depart_employe.py, 10/11/2026).
                 "validate": ["customization_app.depart_employe.employee_validate",
                              "customization_app.paie.employe_validate"]},
    # Fiche de paie : règles tunisiennes (CNSS, IRPP, CSS, 26 jours) posées APRÈS le calcul HRMS (paie.py).
    # Avance mise sur la fiche par la direction : soldée à la validation, de nouveau due à l'annulation (avance_salaire).
    "Salary Slip": {"validate": "customization_app.paie.calculer_fiche",
                    "on_update": "customization_app.paie.synchroniser_virement",
                    "on_update_after_submit": "customization_app.paie.synchroniser_virement",
                    "on_submit": "customization_app.avance_salaire.fiche_validee",
                    "on_cancel": ["customization_app.avance_salaire.fiche_annulee",
                                  "customization_app.paie.synchroniser_virement"]},
    # Vérification FINALE du stock d'un employé parti terminée → stock restant au magasin, entrepôt fermé.
    "Verification Stock": {"on_update": "customization_app.depart_employe.stock_apres_verification"},
    "Config Optimisation Tournees": {"on_update": "customization_app.domicile_employe.depuis_config"},
    # Congés & récupérations : chaque jour d'absence approuvé = une Tâche de travail « toute la
    # journée » dans le calendrier (remplace le Server Script « Generer » sur Attendance), retirée
    # à l'annulation. Voir conges_recuperations.py.
    # Barre « réunion qui approche » des participants (24/11/2026) : réunion déplacée → « entré » effacé ; tout
    # changement → les barres se mettent à jour (reunion_activite.py).
    "Reunion Activite": {
        "validate": "customization_app.reunion_activite.reunion_validate",
        "after_insert": "customization_app.reunion_activite.signaler_reunion",
        "on_update": "customization_app.reunion_activite.signaler_reunion",
        "on_trash": "customization_app.reunion_activite.signaler_reunion",
    },
    "Leave Application": {
        "before_validate": "customization_app.conges_vacances.verifier_groupe",
        "before_cancel": "customization_app.conges_vacances.verifier_groupe",
        "on_submit": ["customization_app.conges_vacances.completer_presence",
                      "customization_app.conges_recuperations.leave_application_on_submit",
                      # Jour de récupération gardé puis redemandé : utilisé, ou de nouveau gardé si la demande est refusée.
                      "customization_app.recuperation_jours.demande_traitee",
                      "customization_app.conges_recuperations.signaler_changement"],
        "on_cancel": ["customization_app.conges_vacances.annuler_autres_parts",
                      "customization_app.conges_recuperations.leave_application_on_cancel",
                      "customization_app.conges_recuperations.signaler_changement"],
        # Barre « demandes de congé à valider » des valideurs : à jour dès qu'une demande naît ou change (24/11/2026).
        "after_insert": "customization_app.conges_recuperations.signaler_changement",
        "on_update": "customization_app.conges_recuperations.signaler_changement",
        "on_trash": ["customization_app.conges_vacances.verifier_groupe",
                     "customization_app.recuperation_jours.demande_supprimee",
                     "customization_app.conges_recuperations.signaler_changement"],
    },
    "Mes Interventions Employe": {
        "before_submit": "customization_app.api.before_submit_mes_interventions",
    },
    # Stock par entrepôt : un transfert en attente de la confirmation d'un employé ne se soumet que par
    # la page (valider_transfert) — jamais depuis le formulaire Stock Entry (MAT-STE-2026-00104, 02/10/2026).
    "Stock Entry": {
        # Reconditionnement : un seul produit fini, pas de taux aberrant (30/10/2026).
        "validate": "customization_app.stock_reconditionnement.stock_entry_validate",
        "before_submit": ["customization_app.stock_entrepots.stock_entry_before_submit",
                          "customization_app.pertes_stock_defectueux.autoriser_sortie"],
    },
    # Le stock d'un employé ne se rapproche que par une vérification (page) : jamais depuis le formulaire.
    "Stock Reconciliation": {
        "before_submit": "customization_app.stock_entrepots.stock_reconciliation_before_submit",
    },
    # Caisse journalière, double validation : une clôture (comptée par l'employé) ne se soumet que par la
    # collecte du responsable (caisse_collecte), une passation que par sa réception — jamais depuis le formulaire.
    "Cloture Caisse": {
        "before_submit": "customization_app.caisse_collecte.cloture_caisse_before_submit",
        # Le rappel « caisses non comptées » de chacun se recalcule dès qu'un comptage naît ou disparaît.
        "after_insert": "customization_app.caisse_collecte.oublier_rappels",
        "on_trash": "customization_app.caisse_collecte.oublier_rappels",
    },
    "Passation Caisse": {
        "before_submit": "customization_app.caisse_collecte.passation_caisse_before_submit",
    },
    # La file « Facture Achat a Saisir » (captures de la caisse) se rattache toute
    # seule aux vraies factures d'achat : appariement (fournisseur, n°), copie du
    # justificatif scanné, statut « Saisie » à la soumission.
    "Purchase Invoice": {
        # Date de comptabilisation = date de la facture du fournisseur tant qu'on n'a pas choisi autrement (31/10/2026).
        "before_validate": "customization_app.achats_dates.suivre_date_facture",
        # Les achats se réceptionnent en magasin (30/10/2026).
        "validate": "customization_app.achats_magasin.forcer_entrepot_magasin",
        # on_update, pas validate : au validate la facture n'existe pas encore et
        # une insertion qui échoue ensuite laisserait un lien vers un fantôme.
        "on_update": "customization_app.caisse_depenses.pi_lier_fiche_caisse",
        "on_submit": "customization_app.caisse_depenses.pi_marquer_fiche_saisie",
        "on_cancel": "customization_app.caisse_depenses.pi_rouvrir_fiche",
    },
    # BL de caisse -> reçu d'achat : le reçu créé depuis une fiche BL
    # (custom_fiche_caisse) se lie à sa fiche et reçoit le justificatif.
    "Purchase Receipt": {
        "validate": "customization_app.achats_magasin.forcer_entrepot_magasin",
        "on_update": "customization_app.caisse_depenses.pr_lier_fiche_caisse",
        "on_submit": "customization_app.caisse_depenses.pr_lier_fiche_caisse",
        "on_cancel": "customization_app.caisse_depenses.pr_detacher_fiche_caisse",
    },
    # BL de caisse -> COMMANDE d'achat : à la soumission, l'avance de caisse
    # devient un paiement lié à la commande (avance fournisseur native) ; la
    # facture se crée ensuite depuis une ou plusieurs commandes.
    "Purchase Order": {
        "validate": "customization_app.achats_magasin.forcer_entrepot_magasin",
        "on_update": "customization_app.caisse_depenses.po_lier_fiche_caisse",
        "on_submit": "customization_app.caisse_depenses.po_convertir_avances",
        "on_cancel": "customization_app.caisse_depenses.po_detacher_fiche_caisse",
    },
    # Zones magasin : la table « Zones magasin » de la fiche réécrit « Emplacement Magasin ».
    "Item": {
        "validate": "customization_app.zones_magasin.item_validate",
    },
    "Tache de travail": {
        "before_save": ["customization_app.prospection.verifier_tache",
                        "customization_app.api.before_save_tache_de_travail",
                        # La tâche d'une vérification de stock ne se clôture pas à la main : elle passe au vert
                        # quand l'employé et le responsable ont accepté les mêmes quantités (23/11/2026).
                        "customization_app.stock_entrepots.tache_avant_enregistrement",
                        # Heure, type ou employé changés le jour même après 8h30 : noté sur la tâche, pour que
                        # « Ma journée » la signale au technicien (tache_changement.py).
                        "customization_app.tache_changement.noter"],
        # ATTENTION : « after_save » n'est pas un événement Frappe — le
        # framework ne l'appelle jamais. Ce hook est donc inactif depuis sa
        # mise en place. Laissé en l'état : l'activer ferait tourner pour la
        # première fois un code qui écrit dans tabIntervention.
        "after_save": "customization_app.api.after_save_tache_de_travail",
        # on_update couvre la création et la modification. after_delete, et non
        # on_trash, car on_trash se déclenche AVANT la suppression de la ligne :
        # le recalcul verrait encore la tâche.
        "on_update": [
            # L'alignement d'abord : il peut faire passer la commande à 100 %
            # livré, ce que le calcul d'anomalie doit voir.
            "customization_app.per_delivered_montant.on_tache_change",
            "customization_app.commande_alertes.on_tache_change",
            # Atelier osmoseurs : la clôture de la dernière tâche liée valide le dossier.
            "customization_app.reparation_osmoseur.on_tache_change",
            # Tâche affectée au partenaire : un partage manuel (lecture) de la commande passe en écriture
            # AVANT le Server Script « Autorisation Sales order partenaire » (partage_commande_partenaire).
            "customization_app.partage_commande_partenaire.on_tache_update",
            # Suivi terrain : employé, heure, statut ou position changés → la page se recharge tout de suite.
            "customization_app.flotte_gps.on_tache_change",
            # Commande du site : l'état du rendez-vous part sur sa commande WooCommerce (« Mon compte »).
            "customization_app.rdv_site.sur_tache",
            # Tâche rattachée à une activité du Suivi d'activité : à la clôture, son compte rendu y revient en note.
            "customization_app.activite_taches.on_tache_update",
        ],
        # Tâche supprimée : les simples renvois (ligne d'appel, message GPS, tournée,
        # visite) sont vidés AVANT le contrôle des liens — sinon une liste d'appels
        # validée rend la tâche insupprimable. Voir suppression_tache.
        "on_trash": "customization_app.suppression_tache.on_trash_tache",
        "after_delete": [
            "customization_app.commande_alertes.on_tache_change",
            "customization_app.reparation_osmoseur.on_tache_change",
            "customization_app.flotte_gps.on_tache_change",
            "customization_app.rdv_site.sur_tache",
        ],
    },
    "Delivery Note": {
        # Échange « E-… » : la pièce remise sort par sa propre ligne à 0 DT,
        # posée avant la validation ERPNext (qui la complète) …
        "before_validate": [
            # Date du BL = jour de sa validation (03/12/2026, date_bl) : en premier, pour que tout ce qui suit
            # (et les contrôles d'ERPNext) voie la vraie date.
            "customization_app.date_bl.dater_a_la_validation",
            "customization_app.retour_echange.poser_composants",
            # Commande Aramex : chaque ligne sort (ou rentre, BL de retour) du Magasin,
            # quelle que soit la sortie principale de l'article. Après poser_composants,
            # pour couvrir aussi les lignes qu'il ajoute.
            "customization_app.aramex_stock.delivery_note_before_validate",
        ],
        # … et remise à 0 DT après ; les packed items du bundle d'échange
        # (pièce reprise à −1, pièce remise) sont retirés : le stock ne doit
        # bouger qu'une fois, par la ligne.
        "validate": [
            # Le BL ne sort pas moins cher que sa commande parce que la règle de prix s'est réappliquée (marge
            # minimale ou majoration relevées sur la commande, perdues sur le BL — 27/11/2026, bl_prix_commande).
            "customization_app.bl_prix_commande.delivery_note_validate",
            "customization_app.retour_echange.retirer_pieces_reprises",
        ],
        # Après update_prevdoc_status d'ERPNext : la commande passe à 100 %
        # livré si ses BL validés couvrent son TTC, ce que le calcul standard
        # sur les quantités rate en cas d'échange d'article.
        "on_submit": [
            "customization_app.per_delivered_montant.on_delivery_note_change",
            "customization_app.commande_alertes.on_delivery_note_change",
            # Un BL d'échange (bundle « E-… » à ligne négative) fait rentrer la
            # pièce reprise par un BL retour créé et validé ici même.
            "customization_app.retour_echange.on_submit_bl",
            # Qui a fait sortir les articles du Magasin : magasinier principal = normal,
            # quelqu'un d'autre = sortie exceptionnelle « À vérifier » (sorties_magasin).
            "customization_app.sorties_magasin.delivery_note_on_submit",
            # Machine rendue (BL de retour) : son échéancier d'entretien est ANNULÉ (toute la quantité rendue) ; une
            # machine qui revient sur la même commande le retrouve (amendement). EN DERNIER, ne bloque jamais (26/11/2026).
            "customization_app.retours_machines.on_submit_delivery_note",
        ],
        # Un BL en BROUILLON créé, modifié ou supprimé change la pastille « BL à
        # valider » de sa commande (commande_alertes, filtre de la liste).
        # Et un BL du Magasin qui ENTRE en attente d'approbation prévient le magasinier principal.
        "after_insert": ["customization_app.commande_alertes.on_delivery_note_change",
                         "customization_app.sorties_magasin.delivery_note_on_update"],
        "on_update": ["customization_app.commande_alertes.on_delivery_note_change",
                      "customization_app.sorties_magasin.delivery_note_on_update"],
        "after_delete": "customization_app.commande_alertes.on_delivery_note_change",
        # Annuler l'échange annule sa reprise ; la reprise ne s'annule pas seule.
        "before_cancel": ["customization_app.retour_echange.before_cancel_bl",
                          # Un BL de retour qui a donné un avoir au client ne s'annule pas tant que l'avoir
                          # existe (29/12/2026, avoir_retour).
                          "customization_app.avoir_retour.before_cancel_bl"],
        "on_cancel": [
            "customization_app.api.on_delivery_note_cancel",
            "customization_app.per_delivered_montant.on_delivery_note_change",
            "customization_app.commande_alertes.on_delivery_note_change",
            # ERPNext vient de recalculer le statut de livraison de la commande :
            # une commande FERMÉE doit rester « Closed » (fermeture_commande).
            "customization_app.fermeture_commande.on_delivery_note_change",
            # Un retour annulé remet la machine chez le client : l'échéancier qu'il avait annulé est rétabli (26/11/2026).
            "customization_app.retours_machines.on_cancel_delivery_note",
        ],
        "after_cancel": "customization_app.api.on_delivery_note_cancel",
    },
    "Sales Order": {
        # Commande Aramex : ses lignes visent le Magasin (réservation au bon entrepôt) —
        # la sortie principale de l'article ne s'applique pas. Voir aramex_stock.
        # Frais de livraison (03/12/2026) : EN PREMIER, la ligne Livraison d'une commande à livrer est calculée selon
        # les « Regles Livraison » — ERPNext refait ensuite totaux et échéancier, la marge et la carte passent après.
        # L'installation (« Regles Installation ») passe AVANT la livraison : elle la remplace quand il y en a une.
        "before_validate": ["customization_app.plafond_ristourne.verifier_commande",
                            "customization_app.installation_commande.appliquer_sur_commande",
                            "customization_app.frais_livraison.appliquer_sur_commande",
                            "customization_app.aramex_stock.sales_order_before_validate",
                            # Majoration carte : les échéances telles qu'elles arrivent de l'écran, gardées de
                            # côté avant qu'ERPNext ne les recalcule depuis leurs parts (majoration_carte).
                            "customization_app.majoration_carte.memoriser_echeancier"],
        # Marge minimale : APRÈS le validate d'ERPNext (qui ré-applique la règle de prix et recalcule
        # le prix), relève les lignes sous la marge plancher et refait les totaux (marge_minimale).
        "validate": ["customization_app.marge_minimale.sales_order_validate",
                     # Bon de réduction (04/12/2026) : la main d’œuvre d’entretien baisse du montant du bon —
                     # APRÈS la marge (prix HT d'un document exonéré déjà posés), AVANT la carte, qui majore
                     # ce prix réduit (bons_reduction).
                     "customization_app.bons_reduction.appliquer_sur_commande",
                     # Paiement par carte : la part réglée par carte est majorée du taux réglé (2 %), la
                     # majoration répartie sur les prix de tous les articles — APRÈS la marge minimale, dont
                     # le prix relevé sert de base (majoration_carte, 18/11/2026).
                     "customization_app.majoration_carte.sales_order_validate",
                     # Échéancier : moyen de paiement obligatoire sur une vente seulement (plus un reqd global
                     # qui cassait les factures d'achat — 31/10/2026).
                     "customization_app.echeancier.exiger_mode_de_paiement",
                     # Une ligne « Avoir client » ne dépasse jamais l'avoir utilisable du client (17/11/2026).
                     "customization_app.avoir_client.verifier_avoir_echeancier",
                     "customization_app.accord_commande.figer",
                     "customization_app.plafond_commandes.avertir_commande"],
        # Même contrôle quand l'échéancier d'une commande DÉJÀ validée est modifié (validate n'y passe pas).
        "before_update_after_submit": ["customization_app.avoir_client.verifier_avoir_echeancier",
                                       # Le verrou « total des paiements = total de la commande », côté serveur
                                       # (il vivait dans un Server Script éteint le 07/10/2026 — echeancier).
                                       "customization_app.echeancier.verifier_total_echeancier",
                                       # Carte choisie APRÈS validation : les prix ne bougent plus, on le dit.
                                       "customization_app.majoration_carte.avertir_apres_validation"],
        # on_update se déclenche à l'enregistrement d'un brouillon ET à la
        # validation : ajouter une ligne de main d'œuvre à un devis non validé
        # met donc aussitôt l'anomalie à jour. on_submit seul l'aurait raté.
        "on_update": "customization_app.commande_alertes.on_sales_order_change",
        "on_update_after_submit": "customization_app.commande_alertes.on_sales_order_change",
        # Cascade d'annulation : BL annulés PUIS SUPPRIMÉS, retours d'abord (magasin désactivé réactivé le temps du
        # reposting, stock repris transféré au magasin par défaut) ; échéanciers ANNULÉS avec un commentaire (plus
        # jamais supprimés, 26/11/2026), fiche client commentée, listes d'appels brouillon dégagées, lignes de
        # calendrier remises en attente ; puis paiements et écritures annulés et supprimés (repris du Server Script
        # « cancel sales order payment », éteint par le patch script_annulation_commande_dans_l_app).
        "before_cancel": "customization_app.annulation_commande.before_cancel_sales_order",
        # Une commande ANNULÉE se supprime même encore liée ailleurs : les
        # références bloquantes sont retirées avant le contrôle des liens, y compris
        # celle des échéanciers annulés (commentaire 🗑️).
        "on_trash": "customization_app.annulation_commande.on_trash_sales_order",
        # Bon de réduction : « Utilisé » à la validation de la commande, de nouveau « Émis » si elle est annulée.
        "before_submit": "customization_app.plafond_ristourne.verifier_commande",
        # Machine à construire chez nous et pas déjà prête en stock : tâche « 🔧 Construction » (10/12/2026).
        "on_submit": ["customization_app.bons_reduction.marquer_utilise",
                      "customization_app.construction_machine.sur_commande_validee"],
        "on_cancel": [
            "customization_app.bons_reduction.liberer",
            "customization_app.api.on_sales_order_cancel",
            "customization_app.commande_alertes.on_sales_order_change",
            # SMS d'annulation aux numéros du client, commandes WEB uniquement.
            # Mis en file d'attente : la passerelle attend jusqu'à 15 s par
            # numéro, l'annulation ne doit pas patienter.
            "customization_app.sms_annulation.on_sales_order_cancel",
        ],
    },
    # Le temps de sa validation, un encaissement réécrit l'échéancier des commandes qu'il encaisse (Server Script
    # « Traitement des encaissement ») : le verrou « échéancier = total » se tait pour CE traitement seulement,
    # plus à vie sur les commandes qu'il a touchées (27/11/2026, echeancier.verrou_exempte).
    "Encaissement Paiement": {
        "before_submit": "customization_app.echeancier.marquer_outil_encaissement",
    },
    # Numérotation auto de la facture (remplace le Server Script « Generation N Facture »).
    # Devis : mêmes règles de prix que la commande (prix HT sur document exonéré, marge minimale).
    "Quotation": {
        # Livraison et installation : le MÊME calcul que la commande (04/12/2026, calculatrice_services) — installation
        # d'abord, elle remplace la livraison.
        "before_validate": ["customization_app.installation_commande.appliquer_sur_commande",
                            "customization_app.frais_livraison.appliquer_sur_commande"],
        "validate": "customization_app.marge_minimale.sales_order_validate",
    },
    "Sales Invoice": {
        "before_insert": "customization_app.facturation_numbering.set_numero_facture",
        # Lignes composants d'un échange : marque reprise du BL avant le
        # contrôle « Commande client requise » (SalesInvoiceEchange).
        "before_validate": [
            "customization_app.retour_echange.marquer_composants_facture",
            # Facture d'une commande déjà encaissée : l'échéancier recopié (relevé des paiements de la
            # caisse) est ramené au reste à payer avant le contrôle d'ERPNext (echeancier_facture).
            "customization_app.echeancier_facture.aligner_echeancier_avances",
            "customization_app.credit_facture.appliquer_echeance",
        ],
        "validate": [
            "customization_app.ristourne_facture.apply_order_discounts",
            # La facture reprend les lignes du BL d'échange : packed items du
            # bundle retirés, lignes composants remises à 0 DT comme sur le BL.
            "customization_app.retour_echange.retirer_pieces_reprises",
            "customization_app.echeancier.exiger_mode_de_paiement",
            # La série repart à 1 chaque 1er janvier : un brouillon redaté dans une autre année à sa
            # validation reprend un numéro dans la série de sa nouvelle année (17/12/2026).
            "customization_app.facturation_numbering.renumeroter_si_l_annee_change",
            # Dernier rempart : un numéro de facture déjà porté par une autre facture de l'année
            # est refusé, quel que soit le script qui l'a choisi (19 doublons le 07/10/2026).
            "customization_app.facturation_numbering.refuser_numero_en_double",
        ],
        # Annuler une facture rend le paiement à la ou aux commandes qui l'ont
        # générée, au prorata de leurs lignes. Le plan se calcule AVANT
        # l'annulation (les affectations existent encore) et s'applique APRÈS
        # (ERPNext a détaché la facture). Remplace les Server Scripts « cancel
        # Invoice order Payment » et « traitement paiement après annulation
        # facture », qui ignoraient les commandes WEB1 et supprimaient le
        # paiement au lieu de l'amender.
        "before_cancel": "customization_app.annulation_facture.before_cancel_sales_invoice",
        "on_cancel": "customization_app.annulation_facture.on_cancel_sales_invoice",
    },
    # Les motifs « sans tâche » regardent OÙ sont parqués les paiements liés (19/08/2026) :
    # un encaissement de dette doit requalifier la commande tout de suite, pas à 04h00.
    # Une écriture saisie À LA MAIN qui fait ENTRER de l'argent dans « Espèces » depuis un compte qui n'est ni le coffre ni
    # une banque est refusée (25/11/2026 : deux « Achat divers » saisis à l'envers gonflaient la caisse de 313 DT).
    "Journal Entry": {
        "validate": "customization_app.caisse_regularisations.controler_ecriture_especes",
        # L'écriture d'une traite de « Factures à payer » annulée depuis sa fiche annule son ordre de
        # paiement en attente (19/12/2026, OP-2026-02535 resté orphelin).
        # Sortie d'argent d'une avance sur salaire annulée depuis la caisse : l'avance suit (26/12/2026).
        "on_cancel": ["customization_app.caisse_depenses.je_annuler_ordre_traite",
                      "customization_app.avance_salaire.ecriture_annulee"],
        # L'avoir d'un retour réglé ne s'annule qu'avec ses dettes (31/12/2026, n° 176).
        "before_cancel": "customization_app.dette_reglement_retour.proteger",
    },
    "Payment Entry": {
        # Conserver la réception initiale du chèque/de la traite avant sa copie bancaire.
        "before_insert": "customization_app.reception_reglement.before_insert",
        # Pendant un encaissement de dettes sur téléphone, identifier les nouvelles pièces du script.
        "after_insert": "customization_app.caisse_encaissement_dettes.paiement_insere",
        # Lignes de référence en double (une par commande, converties vers la même facture par ERPNext) :
        # fusionnées sur un brouillon/amendement, sinon « Duplicate entry in References » (01/10/2026).
        "before_validate": "customization_app.paiement_references.before_validate",
        "on_submit": "customization_app.commande_alertes.on_payment_entry_change",
        "on_cancel": "customization_app.commande_alertes.on_payment_entry_change",
    },
    # Partage avec le partenaire à la création, retrait à la validation — avec
    # ignore_share_permission, ce que les deux Server Scripts remplacés (éteints
    # par patch) ne pouvaient pas faire : un Maintenance Manager ne validait plus.
    "Liste Appelle Entretien": {
        # Le partage automatique avec le compte partenaire (after_insert → partage_partenaire.partager) est RETIRÉ le
        # 03/10/2026 : le partenaire n'appelle pas nos clients, il exécute les tâches qu'on lui affecte.
        # Le retrait à la validation (on_submit → retirer_partages) est RETIRÉ le 06/11/2026 : plus aucune liste ne
        # partageait rien, il ne supprimait donc QUE les partages posés par les tâches partenaire encore ouvertes
        # (Server Script « Autorisation Sales order partenaire ») — le partenaire perdait l'accès au client de sa
        # tâche (Tache-09310). Réparation : patches/reposer_partages_taches_partenaire.
        # Lignes « a été appelé » → cases du client + visites marquées appelées (remplace le Server Script « update donnee appelle »).
        "on_update": "customization_app.liste_appels.synchroniser_appels",
        # Repris des Server Scripts « Valider Liste appelle » (Before Save = validate : enregistrement ET validation
        # finale) et « validation finale liste appelle » (Before Submit), éteints par le patch listes_appels_dans_l_app
        # (26/11/2026) : lignes non appelées acceptées (elles reviennent), « pas de système » = échéancier ANNULÉ,
        # Non / Non = échéancier gardé.
        "validate": "customization_app.liste_validation.controle_saisie",
        "before_submit": "customization_app.liste_validation.validation_finale",
    },
    # Recalage des visites suivantes sur la date réelle d'un entretien (repris du Server Script « Update Schedule based
    # on Real Date », Before Save d'un document validé, éteint par le patch script_date_reelle_dans_l_app, 26/11/2026).
    "Maintenance Schedule": {
        "before_update_after_submit": "customization_app.Maintenance.echeancier_hooks.before_update_after_submit",
    },
    # Une fiche client créée par le compte partenaire est « gérée par le partenaire » : exclue de nos relances.
    "Customer": {
        "before_insert": "customization_app.partenaire_clients.customer_before_insert",
        # Ses échéanciers ANNULÉS (plus supprimés depuis le 26/11/2026) partent avec lui, sinon ils bloquent sa suppression.
        "on_trash": "customization_app.annulation_commande.on_trash_customer",
    },
    # Le dernier commentaire d'une commande est recopié sur la fiche (pastille + filtre de la liste, écran Commandes à traiter).
    "Comment": {
        "after_insert": "customization_app.commentaires_commande.comment_change",
        "on_update": "customization_app.commentaires_commande.comment_change",
        "after_delete": "customization_app.commentaires_commande.comment_change",   # après la suppression (on_trash voit encore la ligne)
    },
}

# Scheduled Tasks
# ---------------

# scheduler_events = {
# 	"all": [
# 		"customization_app.tasks.all"
# 	],
# 	"daily": [
# 		"customization_app.tasks.daily"
# 	],
# 	"hourly": [
# 		"customization_app.tasks.hourly"
# 	],
# 	"weekly": [
# 		"customization_app.tasks.weekly"
# 	],
# 	"monthly": [
# 		"customization_app.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "customization_app.install.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "customization_app.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "customization_app.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["customization_app.utils.before_request"]
# after_request = ["customization_app.utils.after_request"]

# Job Events
# ----------
# before_job = ["customization_app.utils.before_job"]
# after_job = ["customization_app.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"customization_app.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Load my JS globally in the Desk (ERPNext admin interface)
app_include_js = [_js("stock_achats_assistant.js"),
                  _js("customer_quick_entry.js"),
                  _js("delivery_note_echange.js"),
                  _js("caisse_impayes.js"),
                  _js("traites.js"),
                  _js("caisse_bascule_pas_paye.js"),
                  _js("custom_calendar.js"),
                  _js("mes_interventions_employe.js"),
                  _js("pos_auto_customer.js"),
                  _js("buying_item_query_override.js"),
                  # Écriture / Rapprochement de stock : les modèles à variantes
                  # suivis en stock (AP-M…) sont proposés (query.stock_item_query).
                  _js("stock_item_query_override.js"),
                  _js("calendrier_rdv_button.js"),
                  # Retour d'un article ou avoir : une seule fenêtre pour la commande et pour Stock (n° 176).
                  _js("reglement_retour.js"),
                  _js("sales_order_avoir.js"),
                  # La case « Appliquer Ristourne » doublée dans « Termes de paiement », liée à celle d'en haut.
                  _js("sales_order_ristourne_miroir.js"),
                  _js("sales_order_plafond.js"),
                  _js("rapprochement_credit.js"),
                  # Livraison partielle : bandeau livré / réglé / dette réelle et bouton
                  # « Régulariser sur le livré » (livraison_partielle.py).
                  _js("sales_order_livraison_partielle.js"),
                  # Liste des commandes : bouton « Livraisons partielles » — toutes
                  # les commandes livrées en partie, dette surévaluée ou non, avec
                  # le même bouton « Régulariser » que la fiche.
                  _js("sales_order_list_livraisons_partielles.js"),
                  _js("tache_liste_groupe.js"),
                  # « 👥 Réunion » : une tâche « Autre » par participant, titre choisi.
                  _js("tache_reunion.js"),
                  # « Ma journée » : la fenêtre où chacun termine ses
                  # interventions du jour, depuis la liste ou le calendrier des
                  # tâches. Une FENÊTRE et non une page — elle sert sur le
                  # téléphone, entre deux interventions.
                  # Position du téléphone relevée à chaque action (clôture, photo, appel, caisse) : suivi terrain.
                  _js("flotte_position.js"),
                  # Solde en main partagé par l’en-tête du bureau et Ma journée.
                  _js("ma_caisse.js"),
                  _js("ma_journee.js"),
                  # Stock cible (réglage + fiche véhicule) : articles suivis seulement,
                  # et « Coller une liste » pour saisir des dizaines de lignes en un bloc.
                  _js("stock_cible_liste.js"),
                  # Calendrier des tâches : « 🗺️ Optimiser la journée » (tournee_optimisation.py).
                  _js("geocodage_positions.js"),
                  _js("optimiser_tournees.js"),
                  # Le dialogue de création d'un bordereau Aramex, partagé par la fiche
                  # commande et « Ma journée » (aramex_expedition / planning_employe).
                  _js("aramex_dialogue.js"),
                  _js("taches_gestion_groupe.js"),
                  # Fiche tâche : un lien « Maps » cliquable sous « Lien Google Map » — le lien de la tâche, sinon
                  # celui de l'adresse, sinon sa position (dite approximative quand elle l'est) — tache_position.py.
                  _js("tache_position.js"),
                  # Fiche tâche d'un employé hors de ma liste : ouverte à tous, mais en consultation seule (tache_lecture.py).
                  _js("tache_lecture.js"),
                  # Technicien en écran simplifié : la commande en trois gestes depuis la clôture — ses articles
                  # (son stock, ou hors stock marqué), le total, le règlement (commande_technicien.py).
                  _js("commande_technicien.js"),
                  _js("tache_cloture_partenaire.js"),
                  # Sous-traitants (30/10/2026) : accueil sur le calendrier + Ma journée, clôture mobile
                  # (articles de son stock + règlement), création en un geste depuis la liste des employés.
                  _js("sous_traitant.js"),
                  _js("cloture_sous_traitant.js"),
                  _js("sous_traitant_admin.js"),
                  # Coloration des anomalies dans la liste des commandes.
                  # Volontairement en app_include_js et non en doctype_list_js :
                  # woocommerce_fusion réassigne listview_settings["Sales Order"]
                  # et son fichier est concaténé après le nôtre.
                  _js("sales_order_list_alertes.js"),
                  # Boutons de suivi des appels sur les commandes WEB.
                  _js("sales_order_appels.js"),
                  # Envoi groupé SMS / e-mail depuis la liste des commandes.
                  _js("sales_order_sms_groupe.js"),
                  # Clôture guidée des tâches : photos obligatoires + code superviseur.
                  _js("tache_photos_cloture.js"),
                  # « 🔧 Machine reprise » : le dialogue commun à Ma journée et à la fiche de la tâche (bouton orange).
                  _js("tache_machine_reprise.js"),
                  # Réparation osmoseurs : « la machine est réparée — et maintenant ? » posé à celui qui clôture la
                  # réparation, dialogue « Rendre au client » partagé, bandeau sur la commande / le BL du client.
                  _js("reparation_osmoseur_sortie.js"),
                  # … et le rappel qui s'impose à l'écran de la personne du suivi des restitutions : fenêtre devant
                  # tout + pastille permanente, tant que des machines de l'atelier attendent une réponse.
                  _js("reparation_osmoseur_rappel.js"),
                  # Caisse : « comptez vos caisses non comptées » — fenêtre devant tout + pastille rouge, pour chacun,
                  # sur SA caisse, tant qu'un jour passé reste sans comptage (caisse_collecte.mes_caisses_non_comptees).
                  _js("caisse_rappel.js"),
                  _js("suivi_activite_onglet.js"),  # l'onglet « Suivi d'activité » ouvre l'outil
                  _js("situation_mensuelle_clic.js"),  # graphes Situation Mensuelle et Pertes et Profits → page de détail
                  _js("bl_magasin_alerte.js"),  # bandeau rouge du magasinier principal : BL à approuver / à vérifier
                  _js("conges_a_valider.js"),  # barre orange des valideurs de congés (Congés RH) : demandes à valider
                  # barre rouge des personnes prévenues d'un client « Pas content » de son entretien (avis_entretien).
                  _js("avis_pas_content.js"),
                  # barre jaune puis rouge des participants d'une réunion (1 h avant) ; empile aussi les autres barres.
                  _js("reunion_barre.js"),
                  # Évaluation du trimestre à remplir (autonomie, note de la direction) : barre jaune à J-10 (09/12/2026).
                  _js("evaluation_trimestre_barre.js"),
                  # Avance sur salaire (26/12/2026) : à accorder (gérant), à confirmer (employé), à décider (direction).
                  _js("avance_salaire_barre.js"),
                  # Alerte du lundi : clients à relancer cette semaine, pour les responsables autres que Salma (11/12/2026).
                  _js("relance_lundi_barre.js"),
                  # Fenêtre de discussion Raven en bas de l’écran (ordinateur) : Raven 3 n’a plus la sienne (26/12/2026).
                  _js("raven_fenetre.js"),
                  _js("liste_prix_documents_list.js"),  # liste des listes de prix : bouton vers l'assistant
                  # 📨 SMS / e-mail au client depuis la fiche tâche, avec modèles prédéfinis
                  # (technicien + téléphone injectés automatiquement, commande liée si présente).
                  _js("tache_sms_email.js"),
                  # Prise de rendez-vous depuis une commande : bouton rouge au bout de la barre
                  # d'onglets de la fiche, et calendrier des tâches depuis la liste.
                  # ⚠️ APRÈS calendrier_rdv_button.js, dont il appelle `rdvLibre_openOverlay`.
                  _js("sales_order_rdv.js"),
                  # « 🔁 Échange d'articles » sur la commande : ce qu'on envoie sort du stock, ce qui revient est
                  # attendu sur l'écran Livraisons Aramex (echange_aramex).
                  _js("sales_order_echange.js"),
                  # Annuler une commande sans le dialogue « Annuler tous les
                  # documents » : la cascade serveur (annulation_commande.py)
                  # gère déjà BL, échéancier, calendrier, paiements.
                  _js("sales_order_annulation.js"),
                  # Bandeau des tâches de travail liées sur la fiche commande :
                  # type d'intervention, employé, statut, durée, date planifiée.
                  _js("sales_order_tache_details.js"),
                  # 📜 Historique client + « 🔧 À proposer » : listes d'appels, rattrapage, commandes à traiter.
                  # Dossier client : entretien, contrôle PPM et historique des réparations atelier.
                  _js("historique_client.js") + "&revision=dossier-atelier-20261204",
                  # 🎁 Bon de réduction : fenêtre « Offrir un bon » (liste d'appel, intervention, fiche client).
                  _js("bon_reduction.js"),
                  # 🏷 Badges de comportement des clients (paiement, entretien) : fiche client, commande, cartes d'appel.
                  _js("badges_client.js"),
                  # 📇 Carte d'appel commune (style, numéros) : liste d'appel d'entretien et rapport de rattrapage.
                  _js("carte_appel.js"),
                  _js("prospection.js"),
                  _js("clients_b2b_onglet.js")]  # l'onglet « Clients B2B » ouvre le tableau de bord
# Hide filter message shown in the awesomplete dropdown
app_include_css = ["/assets/customization_app/css/hide_filter_message.css",
                   "/assets/customization_app/css/sales_order_payment_terms.css",
                   "/assets/customization_app/css/stock_achats_assistant.css?v=8",
                   # Barre de boutons des formulaires : passe à la ligne au lieu de sortir de l'écran.
                   "/assets/customization_app/css/barre_boutons.css?v=1"]
# doctype_calendar_js = {
#     "Tache de travail": "/assets/customization_app/js/custom_calendar.js"
# }


override_doctype_class = {
	"Customer": "customization_app.customization.SynchroCustomer",
    "Item": "customization_app.customization.CustomItem",
    "Stock Ledger Entry": "customization_app.customization.CustomStockLedgerEntry",
    "Item Price": "customization_app.customization.ItemPrice",
    # « Commande client requise » levé pour les BL retour d'échange et les
    # lignes composants d'un échange (BL et facture).
    "Delivery Note": "customization_app.retour_echange.DeliveryNoteEchange",
    "Sales Invoice": "customization_app.retour_echange.SalesInvoiceEchange",
    # Commande facturée avec une remise de retour : son paiement peut encore être refait (paiement_commande_remisee).
    "Payment Entry": "customization_app.paiement_commande_remisee.PaymentEntryRemise",
    "Journal Entry": "customization_app.paiement_commande_remisee.JournalEntryRemise",
}

override_doctype_dashboards = {
    "Customer": "customization_app.api.get_data"
}
app_ready = "customization_app.patches.override_get_item_details.apply"

# Méthodes appelables depuis le Jinja des print formats.
# bl_sous_garantie : utilisée par « Aqua World BL » pour décider d'imprimer la
# mention de garantie. Un helper plutôt que du Jinja inline, pour résoudre la
# descendance des groupes d'articles en une seule requête.
jinja = {"methods": ["customization_app.jinja_methods.bl_sous_garantie",
                     # majoration_carte(doc) : la mention « dont majoration pour paiement par carte » en bas
                     # de « Aqua World BC » et « Aqua World BL » (majoration_carte.mention).
                     "customization_app.jinja_methods.majoration_carte",
                     # reglement_commande(doc) : comment la commande est payée (moyens, pièces, majoration sur le
                     # paiement par carte) — bas de la commande et du BL (reglement_commande.resume).
                     "customization_app.jinja_methods.reglement_commande"]}

override_whitelisted_methods = {
    "erpnext.stock.get_item_details.get_item_details": "customization_app.get_item_details.get_item_details",
    # Application Raven du téléphone : après la connexion, revenir sur « Autoriser » et non sur /apps (oauth_retour).
    "frappe.integrations.oauth2.authorize": "customization_app.oauth_retour.authorize",
    "erpnext.selling.page.point_of_sale.point_of_sale.get_items": "customization_app.pos_items.get_items",
    # Le Client Script de la Tache de travail appelle « get_customer_booking_info »
    # au chargement de la fiche. Ce nom nu désignait un Server Script API en base,
    # qui plantait sur un rendez-vous incomplet (« can only concatenate str (not
    # "NoneType") »). Frappe consulte ce hook AVANT les Server Scripts, l'appel
    # arrive donc sur la version versionnée et protégée, sans toucher aux fixtures.
    "get_customer_booking_info": "customization_app.api.get_customer_booking_info",
    # Commande fermée sans être entièrement livrée : statut de livraison « Closed »,
    # recalculé à la réouverture (fiche et action groupée de la liste).
    "erpnext.selling.doctype.sales_order.sales_order.update_status":
        "customization_app.fermeture_commande.update_status",
    "erpnext.selling.doctype.sales_order.sales_order.close_or_unclose_sales_orders":
        "customization_app.fermeture_commande.close_or_unclose_sales_orders",
}
fixtures = [
    # Custom Field de ton module
    {
        "doctype": "Custom Field",
        "filters": [
            ["module", "=", "Customize erpnext"],
        ],
    },
    # Property Setter de ton module
    {
        "doctype": "Property Setter",
        "filters": [
            ["module", "=", "Customize erpnext"],
        ],
    },
    # Client Script pour tes doctypes
    {
        "doctype": "Client Script",
        "filters": [
            ["dt", "in", ["Compagne SMS", "Customer", "Liste Appelle Entretien", "Tache de travail"]],
        ],
    },
    # ✅ Server Script
    {
        "doctype": "Server Script",
        "filters": [
            [
                "name",
                "in",
                [
                    # 26/11/2026 : « ajuster rendez vous pris par partenaire » et « cancel sales order payment » ne sont
                    # PLUS des fixtures — repris dans l'app (liste_validation, annulation_commande) et éteints par patch
                    # SEULEMENT si leur code est inchangé. Réimportés de force, ils écrasaient une retouche faite en prod
                    # et pouvaient faire échouer le migrate (tâche planifiée liée à un script en cours de rechargement).
                    "Autorisation Sales order partenaire",
                    "Generation payement",
                    "re-generate payment after sales order",
                    "fill payment schedule row uid",
                    "Traitement des encaissement",
                    # Régénère `dettes_a_encaisser` en FIFO à l'enregistrement. Absent de cette
                    # liste jusqu'ici : toute correction restait locale et le prochain migrate
                    # la réécrasait. Il décide seul des lignes de dette encaissées — il doit
                    # suivre le même chemin que « Traitement des encaissement », qui les exécute.
                    "generartion_list dette",
                    "generer un echeancier de maintenace",
                    "Facturation Auto",
                    "Generation N Facture",
                    "get customer information",
                ],
            ],
        ],
    },
    {"doctype": "Responsable Relance", "filters": [["name", "=", "Default"]]},
    # NOTE : plus AUCUN DocType en fixtures. L'import de fixtures fait
    # delete+insert avec validation → interdit en prod sans developer_mode
    # (CannotCreateStandardDoctypeError). Les DocTypes standards vivent en
    # fichiers de module (customize_erpnext/doctype/…), synchronisés par
    # migrate sans contrainte de developer_mode.
    {
        "doctype": "Number Card",
        "filters": [
            ["name", "in", ["Solde WINSMS", "Expiration WINSMS (jours)", "Solde Caisse", "Espèce à verser"]],
        ],
    },
    # Workspaces personnalisés — UNE seule entrée : deux entrées Workspace
    # distinctes écriraient toutes deux workspace.json et la seconde écraserait
    # la première (seule la dernière survivait). Le filtre "in" les exporte ensemble.
    {
        "doctype": "Workspace",
        "filters": [
            ["name", "in", ["Selling", "Accounting", "Partenaire", "Analyse des Articles", "Buying", "Relances, partenaires et réglages", "Appels",
                            "Clients Pro"]],  # « Clients Pro » : l'onglet du tableau de bord clients-b2b (ensure_onglet_clients_b2b)
        ],
    },
    # Rôle du responsable B2B : seul accès (avec System Manager) à la page clients-b2b et à l'onglet « Clients Pro ».
    {
        "doctype": "Role",
        "filters": [
            ["name", "in", ["Responsable B2B"]],
        ],
    },
    {
        "doctype": "Report",
        "filters": [
            ["name", "in", ["Liste Appels Rattrapage", "Rapport Espece"]],
        ],
    },
]
scheduler_events = {
    # Tâche lourde exécutée une fois par jour (heure gérée par Frappe)
    "daily_long": [
        "customization_app.sessions_articles.purge.quotidienne",
        "customization_app.Maintenance.update_schedule.run_cron",
        # Optimisation des tournées : positions des adresses nouvelles (lien Google Maps, sinon texte).
        "customization_app.tournee_optimisation.geocodage_quotidien",
        # Portail /rdv : secteurs voisins recalculés APRÈS le géocodage de la nuit (centres des secteurs à jour).
        "customization_app.portail_rdv_planning.rafraichir_voisins_nuit",
    ],
    "daily": [
        # Évaluation de fin de trimestre : ouverte à J-10 (questionnaires + alertes), close à la fin du trimestre.
        "customization_app.evaluation_trimestre.tache_quotidienne",
        # Bons de réduction : un bon « Émis » dont la date est passée devient « Expiré ».
        "customization_app.bons_reduction.expirer_les_bons",
        # Jours de récupération par quinzaine : crédite les quinzaines écoulées (Regle Recuperation).
        "customization_app.conges_recuperations.tache_quotidienne",
        # Suivi d'activité : la prochaine réunion d'équipe (toutes les N semaines) créée N jours avant.
        "customization_app.reunion_activite.cron_creer_prochaine",
        # Vérification hebdomadaire des stocks d'employés : fiche + tâches le jour fixé (Config Stock Entrepot).
        "customization_app.stock_entrepots.planifier_verifications",
        "customization_app.comptage_mensuel.preparer_mois",
        # BL du Magasin en attente / sorties exceptionnelles non vérifiées : rappel au magasinier principal.
        "customization_app.sorties_magasin.relance_quotidienne",
        # Rendez-vous à venir sur un employé inactif, vérification finale de départ qui traîne : la direction.
        "customization_app.depart_employe.alerte_quotidienne",
        # Fiches de paie : créées chaque mois, validées toutes seules 4 jours avant la fin du mois (paie.py).
        "customization_app.paie.tache_quotidienne",
        # Règles de livraison : villes encore sans km mesurées, puis règles envoyées au site si l'envoi est coché.
        "customization_app.frais_livraison.envoi_quotidien",
    ],

    "cron": {
        # Lundi–samedi à 07:00 : création liste d'appels
        "30 6 * * 1-6": [
            "customization_app.qualification_appels.run_cron",           # réponses libres de la veille → effets, avant les listes
        ],

        "0 7 * * 1-6": [
            "customization_app.Maintenance.creation_liste_appelle.run_cron",
        ],

        # Lundi–samedi à 10:00 : relance SMS maintenance
        "0 10 * * 1-6": [
            "customization_app.Maintenance.relance_maintenance_sms.run_cron",
        ],

        "5 10 * * 1-6": [
            # 1er SMS de réveil des « À requalifier » 180 j après le dernier appel (jours_reveil_requalifies), puis un par an au plus.
            "customization_app.Maintenance.sms_reveil.run_cron",
        ],

        "15 10 * * 1-6": [
            # 3e SMS de relance d'entretien, avec ou sans bon (tirage au sort), 14 jours après le 2e SMS — éteint tant que
            # la case « Envoyer le 3e SMS » du réglage des bons n'est pas cochée (relance_bon).
            "customization_app.relance_bon.run_cron",
        ],

        # Badges de comportement des clients (badges_client) : tout chaque nuit, le paiement chaque heure de la journée
        # (une dette naît ou se règle dans l'heure ; le badge de la fiche et de la commande est de toute façon relu en direct).
        "25 2 * * *": ["customization_app.badges_client.run_cron_nuit"],
        "35 7-20 * * *": ["customization_app.badges_client.run_cron_heure"],

        # 08:00 et 19:00 : couleurs des tâches du partenaire, brouillons de listes à 0 appel restant validés, compteur
        # matin / soir d'« Appel journalier » (repris du Server Script « ajuster rendez vous pris par partenaire », 26/11/2026).
        "0 8,19 * * *": [
            "customization_app.liste_validation.passage_8h_19h",
        ],

        # 07:30 (après les listes) et 10:30 (après les SMS) : photo de l'entonnoir des relances, signaux rouges par e-mail.
        "30 7,10 * * *": [
            "customization_app.entonnoir_relances.cron_photo",
        ],

        # Tous les soirs à 20:00 : rappel des rendez-vous du lendemain et avis
        # de remise Aramex du jour. Remplace le Server Script « Rappelle Rendez
        # vous », éteint par patch — il tombait 7 soirs sur 30 et, envoyant au
        # fil de la boucle, privait de rappel tous les clients qui suivaient le
        # rendez-vous fautif.
        "0 20 * * *": [
            "customization_app.rappel_rdv.cron_du_soir",
        ],

        # Caisse, toutes les heures : les jours non comptés de chaque caisse, rangés en mémoire pour le rappel qui
        # s'impose à l'écran de chacun (le calcul relit le rapport de chaque jour : jamais dans une session).
        "5 * * * *": ["customization_app.caisse_collecte.calculer_rappels"],

        # Réparation osmoseurs, lundi–samedi à 08:30 : les machines qui attendent depuis trop longtemps (réparées et
        # pas rendues, reçues sans technicien, livraisons pas clôturées) sont rappelées à la personne du réglage.
        "30 8 * * 1-6": ["customization_app.reparation_osmoseur.rappel_quotidien"],

        # Factures demandées par les clients hors B2B après un entretien ou une réparation, lundi–samedi à 08:45 : la
        # facture est créée, puis envoyée par e-mail ; sans e-mail, un SMS le demande au client (facture_demandee).
        "45 8 * * 1-6": ["customization_app.facture_demandee.run_cron"],

        # Réunion d'équipe (Suivi d'activité) : rappel aux participants la veille à 18:00 et le jour à 08:00.
        "0 18 * * *": ["customization_app.reunion_activite.cron_rappel_veille"],
        "0 8 * * *": ["customization_app.reunion_activite.cron_rappel_jour"],

        # Collecte du point d’intervention à J−2 par défaut, heure locale du site.
        "45 19 * * *": ["customization_app.collecte_position.cron"],

        # Optimisation des tournées, 19 h 15 : la proposition du lendemain par e-mail, RIEN n'est appliqué
        # (tournee_du_soir.py) — avant le SMS de 20 h qui annonce l'heure au client.
        "15 19 * * *": ["customization_app.tournee_du_soir.cron"],

        # Tous les jours à 07:30 : création/MAJ liste interventions Nizar
        "30 7 * * *": [
            "customization_app.api.tache_journalier_nizar",
        ],

        # Tous les jours à 03:00 : contrôle/réparation des images (articles & groupes)
        "0 3 * * *": [
            "customization_app.Maintenance.image_monitor.run_cron",
        ],

        # Tous les jours à 04:00 : resynchronisation du champ Anomalie des
        # commandes. Filet de sécurité si un événement a été manqué — import en
        # masse, correction directe en base, suppression non hookée.
        "0 4 * * *": [
            "customization_app.commande_alertes.recalculer_tout",
        ],

        # Tous les jours à 16:00 : actualisation du suivi des colis Aramex.
        # En fin de journée, quand les tournées du transporteur sont faites — et jamais sur les
        # colis déjà livrés, dont l'état ne bougera plus.
        "0 16 * * *": [
            "customization_app.livraison_aramex.run_cron",
        ],

        # Tous les soirs à 21:00 : les tâches du jour (et de la veille) rapprochées des arrêts GPS des
        # véhicules — arrivée, départ, durée réelles sur chaque tâche (Config Flotte GPS).
        "0 21 * * *": [
            "customization_app.flotte_gps.cron_du_soir",
        ],
        # 21 h 10, après l'appariement : sorties de circuit (arrêts inexpliqués, hors horaires, détours) du jour et de la
        # veille, pour la page réservée Sorties de circuit (rôle Sortie Circuit).
        "10 21 * * *": [
            "customization_app.flotte_circuit.cron_du_soir",
        ],
        # Toutes les 2 min, lundi–samedi 7 h–19 h : SMS « en route » / « retard » aux clients d'après la position des
        # véhicules, alerte du rôle Appels sur les retards prévisibles (Config Flotte GPS ; simulé en developer_mode).
        "*/2 7-19 * * 1-6": [
            "customization_app.flotte_gps_messages.cron",
        ],
    },
}

# ⚠️ APRÈS CHAQUE MIGRATION, et pas seulement une fois par patch.
# `bench migrate` REIMPORTE les espaces de travail depuis les fichiers JSON des
# apps : tout raccourci ajouté en base à un espace d'ERPNext (ici « Selling »)
# est effacé au déploiement suivant. Constaté le 31/08/2026 — le raccourci
# « Commandes à traiter », posé par un patch, avait disparu et sa date de
# modification était retombée à celle du fichier. Un patch ne se rejoue pas :
# il faut donc le reposer à chaque migration. La fonction est idempotente.
after_migrate = [
    # Images où la reprise des ventes historiques a déjà tourné en production.
    "customization_app.patches.profils_clients_20261211.execute",
    "customization_app.patches.ensure_plafonds_b2b.execute",
    "customization_app.patches.accords_paiement_commande.execute",
    # Fiches de paie : rôle, champs, composants et structures CDI / CIVP / Gérant, droits, format d'impression.
    "customization_app.paie.installer",
    "customization_app.patches.ensure_geocodage_qualite.execute",
    # Droits du compte MCP Articles sur les formats de fiche (aquaworld_ia), 26/12/2026.
    "customization_app.patches.ensure_droits_formats_fiche.execute",
    # Onglet « Suivi d'activité » + rôles Suivi Activité / Responsable Activité.
    "customization_app.patches.ensure_onglet_suivi_activite.execute",
    # Onglet « Suivi des techniciens » (flotte GPS) : où sont les techniciens, journées par véhicule, réglage.
    "customization_app.patches.ensure_onglet_suivi_terrain.execute",
    # Onglet « Sous-traitant » : poste d'administration des sous-traitants (System Manager), 31/10/2026.
    "customization_app.patches.ensure_onglet_sous_traitant.execute",
    # Onglet « Clients Pro » (tableau de bord clients-b2b) + rôle Responsable B2B, 04/11/2026.
    "customization_app.patches.ensure_onglet_clients_b2b.execute",
    # Le Server Script « renommer tournee » cassait toute création de Tournee Commerciale (champs disparus), 04/11/2026.
    "customization_app.patches.desactiver_script_renommer_tournee.execute",
    # Graphe « Situation Mensuelle » sur 12 mois + raccourci vers la page de détail (onglet Comptabilité).
    "customization_app.patches.ensure_situation_mensuelle.execute",
    # Raccourci « Pertes et Profits (détail) » : choisir ce qui compte dans le graphique Pertes et Profits (05/11/2026).
    "customization_app.patches.ensure_page_pertes_profits.execute",
    "customization_app.patches.ensure_raccourci_commandes_a_traiter.execute",
    # Marge minimale de vente : champs de trace sur la ligne de commande + réglage par défaut (15 %).
    "customization_app.patches.ensure_marge_minimale.execute",
    "customization_app.patches.ensure_raccourci_reparation_osmoseurs.execute",  # "Selling", après "Commandes à traiter"
    # « Rapport Prime » dans l'onglet Banque (workspace importé par bank_retenue_sync).
    "customization_app.patches.ensure_raccourci_rapport_prime.execute",
    "customization_app.patches.ensure_arrete_prime.execute",
    "customization_app.patches.ensure_decision_perte_prime.execute",
    # « Transformation d’articles » dans l'espace Stock, après « Dashboard ».
    "customization_app.patches.ensure_raccourci_transformation_articles.execute",
    # « Zones & sorties d’articles » dans l'espace Stock, après « Transformation d’articles ».
    "customization_app.patches.ensure_raccourci_zones_magasin.execute",
    # « Stock par entrepôt » dans l'espace Stock, après « Zones & sorties d’articles » + premier réglage.
    "customization_app.patches.ensure_stock_entrepots.execute",
    # Pilotage stock & achats : accès dédié, vue des composants/bundles et anticipation.
    "customization_app.patches.ensure_pilotage_stock_achats.execute",
    # « Ensembles de produits » dans l'espace Stock, après « Stock par entrepôt ».
    "customization_app.patches.ensure_ensembles_produits.execute",
    # « Congés & récupérations » dans l'onglet HR + type de congé « Récupération (quinzaine) ».
    "customization_app.patches.ensure_conges_recuperations.execute",
    # Onglet « Relances, partenaires et réglages » (ex « Relances et partenaire », renommé le 19/11/2026) : réservé au
    # rôle « Relances » (attribué par patch restreindre_onglet_relances).
    "customization_app.patches.ensure_onglet_relances.execute",
    # Bloc « Rendez-vous pris » en tête de cet onglet : calendrier à la main / app par un utilisateur / app par le client.
    "customization_app.patches.ensure_bloc_rdv_pris.execute",
    # Section « Livraison et secteurs » de cet onglet : Règles de livraison + secteurs géographiques (03/12/2026).
    "customization_app.patches.ensure_raccourcis_livraison.execute",
    # Section « Fidélisation » de cet onglet : bons de réduction offerts + leur réglage (04/12/2026).
    "customization_app.patches.ensure_raccourcis_bons_reduction.execute",
    # Section « Cagnotte Projets » de cet onglet : taux, groupes et « qui peut accorder » (21/12/2026).
    "customization_app.patches.ensure_raccourci_cagnotte_projets.execute",
    # Onglet « Appels » (poste de Salma) : réservé au rôle « Appels » (attribué par patch attribuer_onglet_appels).
    "customization_app.patches.ensure_onglet_appels.execute",
    # « Tableau des appels » (appels et rendez-vous par utilisateur et par jour) dans l'onglet Appels.
    "customization_app.patches.ensure_raccourci_tableau_appels.execute",
    # Bloc « Mes appels par priorité » tout en haut de l'onglet Appels (HTML/CSS/JS dans blocs_html/).
    "customization_app.patches.ensure_bloc_priorites_appels.execute",
    # Sorties du Magasin : rôle « Magasinier principal » (Hedi, Wassim), champs de vérification du BL, workflow
    # « Validation Magasin » (Approve/Reject réservés au rôle, « Sortie exceptionnelle » ouverte à tous).
    "customization_app.patches.ensure_sorties_magasin.execute",
]

# after_migrate = ["customization_app.patches.override_get_item_details.execute"]

# ⚠️ UNE SEULE AFFECTATION DE `doctype_js` DANS TOUT LE FICHIER. Il y en avait deux — l'une
# pour la facture d'achat, l'autre pour l'article — et Python garde la DERNIÈRE : le bouton
# « 📦 Rattacher des BL » n'a jamais été chargé depuis que la seconde existe. Vérifié le
# 04/09/2026 sur le script réellement injecté dans le formulaire : 51 237 caractères, et pas une
# ligne de `purchase_invoice_caisse`. Tout tient donc ici, et les ajouts se font DANS ce
# dictionnaire, jamais dans un second.
doctype_js = {
    # Fiche Adresse : listes gouvernorat / ville chargées à chaque ouverture (remplace le Client Script en base).
    "Address": ["public/js/address_sectorisation.js", "public/js/address_geocodage.js"],
    # Fiche client : bandeau « géré par le partenaire » + bouton pour (dé)marquer (partenaire_clients).
    "Customer": "public/js/customer_partenaire.js",
    # Facture de vente « Payé » par une dette accordée : la dette restante à côté du statut (facture_dette).
    "Sales Invoice": "public/js/facture_dette_fiche.js",
    # Design d'emballage : envoi à la validation / validation, prime selon le délai (prime_relation_client, 09/12/2026).
    "Design Emballage": "public/js/design_emballage_prime.js",
    # Facture d'achat : bouton « 📦 Rattacher des BL » (bons de livraison capturés en caisse,
    # en attente de leur facture — voir caisse_depenses.bls_en_attente) ; et le panneau qui
    # montre le scan pendant la saisie.
    "Purchase Invoice": ["public/js/purchase_invoice_caisse.js",
                         # « Payé », mais l'argent n'est pas encore sorti : la dette restante (facture_dette).
                         "public/js/facture_dette_fiche.js",
                         "public/js/document_a_saisir.js",
                         # La date de comptabilisation suit la date de la facture du fournisseur (31/10/2026).
                         "public/js/purchase_invoice_dates.js"],
    # Le scan a été pris en caisse et attaché à la fiche de la file, jamais à la pièce qu'on
    # saisit (demande utilisateur 04/09/2026).
    "Purchase Order": ["public/js/document_a_saisir.js", "public/js/achat_sans_facture.js",
                       # Frais d'approche d'un conteneur d'import : douane, transport, LC… dans le prix de revient
                       # (frais_approche.py, 09/12/2026) — bouton sur la commande, validation de la réception.
                       "public/js/frais_approche.js"],
    "Purchase Receipt": ["public/js/document_a_saisir.js", "public/js/frais_approche.js"],
    # La fenêtre « 💰 Frais d'approche » s'ouvre aussi depuis « 🧾 Commandes d'achat » de la liste.
    "Liste Commande Import": "public/js/frais_approche.js",
    # Et sur la fiche de la file elle-meme : c'est la qu'on relit la facture avant de creer la
    # piece, et l'apercu natif de Frappe y est MODAL — il recouvre le formulaire.
    "Facture Achat a Saisir": "public/js/document_a_saisir.js",
    # Item : verrou sync WooCommerce sans image + popup saisie groupée des prix de vente.
    "Item": "public/js/item.js",
    # Commande : boutons « Créer le bordereau Aramex » / étiquette / mise en attente
    # (API Aramex — aramex_expedition.py). woocommerce_fusion a aussi un doctype_js sur
    # Sales Order : Frappe concatène les deux, aucun n'écrase l'autre.
    "Sales Order": ["public/js/sales_order_aramex.js",
                    "public/js/sales_order_entretien.js",
                    # Livraison calculée : retaper le prix de la livraison la garde à la main (frais_livraison).
                    "public/js/sales_order_livraison.js",
                    # Calculatrice « Livraison et main d'œuvre » sous le tableau des articles, en direct
                    # (calculatrice_services, 04/12/2026) — la même sur le devis.
                    "public/js/calculatrice_services.js",
                    # Marge minimale en temps réel + prix HT sur document exonéré (marge_minimale).
                    "public/js/sales_order_marge.js",
                    # Le paiement en un bloc interactif dans « Termes de paiement » : une ligne par moyen, les
                    # montants qui s'équilibrent, et la majoration carte appliquée en temps réel (majoration_carte).
                    "public/js/sales_order_paiement.js",
                    # La partie « Taxes » repliable : le tableau et le total des taxes suivent la section « Taxes ».
                    "public/js/sales_order_taxes_repliables.js",
                    # Commande en litige : la partager avec le partenaire la fait compter au Bilan Vente.
                    "public/js/sales_order_partage_partenaire.js"],
    "Quotation": ["public/js/sales_order_marge.js",
                  # Devis : même livraison / installation que la commande, calculatrice comprise (04/12/2026).
                  "public/js/sales_order_livraison.js",
                  "public/js/calculatrice_services.js"],
    # Fiche Employé : « Départ : transférer son travail » (depart_employe.py).
    "Employee": "public/js/employee_depart.js",
}

# doctype_js = {
#     "Tache de travail": "assets/customization_app/js/custom_calendar.js"
# }
# doctype_js = {
#     "Customer": "public/js/customer_quick_entry.js"
# }

# Item (vue liste) : bouton "Vérification base article"
doctype_list_js = {
    "Customer": "public/js/customer_list_retour_aramex.js",
    "Item": "public/js/item_list.js",
    # Liste des employés : « Nouveau technicien » — utilisateur, rôles, fiche, stock, réglages en un geste.
    "Employee": "public/js/employee_list_arrivee.js",
    # Factures « Payé » dont l'argent n'est pas encore là : la dette restante sous la ligne (facture_dette).
    "Sales Invoice": "public/js/facture_dette_liste.js",
    "Purchase Invoice": "public/js/facture_dette_liste.js",
}
# Plan comptable (arbre) : sections en couleur — comptes fermés en rouge, bancaires en bleu,
# liquidités en vert, liste créance en orange (account_tree.js).
doctype_tree_js = {
    "Account": "public/js/account_tree.js",
}
# Page publique de suivi d'une intervention (lien envoyé par SMS) : /suivi/<code>
website_route_rules = [
    {"from_route": "/suivi/<code>", "to_route": "suivi"},
]

# Sous-traitants : `frappe.boot.sous_traitant` (sous_traitant.py).
boot_session = [
    "customization_app.sous_traitant.boot_session",
    "customization_app.stock_achats_assistant_access.boot_session",
]

# L’accès peut changer avec la date de fin d’une délégation, même si le boot est en cache.
extend_bootinfo = ["customization_app.ma_caisse.extend_bootinfo"]

# Sessions Articles : gardes actives uniquement dans une copie marquée, sans effet sur le site courant.
before_request = ["customization_app.sessions_articles.sandbox.before_request"]
before_job = ["customization_app.sessions_articles.sandbox.before_job"]
doc_events.setdefault("*", {}).update({
    "before_validate": "customization_app.sessions_articles.sandbox.guard_document",
    "before_rename": "customization_app.sessions_articles.sandbox.guard_document",
    "on_trash": "customization_app.sessions_articles.sandbox.guard_document",
})
doc_events["Item"]["after_rename"] = "customization_app.sessions_articles.sandbox.record_rename"


# Suivi des tâches de fond lu par le navigateur (09/12/2026) : un frappe.clear_cache() complet (migrate, création d'une
# page, changement de rôles…) efface toutes les clés du site sauf celles-ci — la rédaction d'une description
# (lci_reglage) et la lecture d'une packing list (lci_packing_list) n'y perdent plus leur résultat.
persistent_cache_keys = ["lci_regler_desc:*", "lci_pl:*"]
