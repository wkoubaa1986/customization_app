"""Portail de rendez-vous : colonne « RDV en ligne » de « Règles d'installation » > Durée par machine (12/12/2026).

Sa consigne : « pour le moment ils seront que sur les installations, entretiens et réparations domestiques », sans
les adoucisseurs, réglé dans son paramétrage central (là où sont ses temps de main d'œuvre). Cochées :
`duree_tache.EN_LIGNE_DEFAUT`, reconnues par leur nom. Rejouable : une colonne où une case est déjà cochée n'est pas
touchée (ses cases sont à lui).
"""
import frappe


def execute():
    from customization_app import duree_tache

    frappe.reload_doc("customize_erpnext", "doctype", "regles_installation_duree")
    frappe.reload_doc("customize_erpnext", "doctype", "regles_installation")
    duree_tache.poser_defauts()             # table vide (site neuf) : ses durées, avec la colonne déjà posée
    filtre = {"parent": "Regles Installation", "parentfield": "durees"}
    if frappe.db.count("Regles Installation Duree", dict(filtre, en_ligne=1)):
        return
    lignes = frappe.get_all("Regles Installation Duree", filters=dict(filtre, categorie=["in", duree_tache.EN_LIGNE_DEFAUT]),
                            pluck="name")
    # Écrites directement : seules ces cases changent (ni validation du réglage ni envoi au site).
    for nom in lignes:
        frappe.db.set_value("Regles Installation Duree", nom, "en_ligne", 1, update_modified=False)
    frappe.clear_document_cache("Regles Installation", "Regles Installation")
    print("RDV en ligne : %d machine(s) cochée(s) sur %d attendues" % (len(lignes), len(duree_tache.EN_LIGNE_DEFAUT)))
