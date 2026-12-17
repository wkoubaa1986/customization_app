"""Accessoires de l’osmoseur. L’article conserve sa date de pose (rythme de la lampe).

ERPNext attend un calendrier par article. Seules les visites encore ouvertes de l’osmoseur
sont reprises lors du rattachement. Elles restent les seules à déclencher des relances.
"""
from __future__ import annotations

import frappe
from frappe.utils import add_years, getdate

from customization_app import pieces_a_changer as PC
from customization_app import relances_config as RC

UV = "F-UV-6w"
ACCESSOIRES = frozenset({UV, *PC.PORTE_FILTRES_RECHANGE})
OSMOSEURS = {"RO_DOM", "RO_COM", "RO_IND", "BIO"}
PIECES_UV = {"L-UV-6w", "T-UV-6w", "A-UV-6w"}


def parc(client, fams):
    """Compter les lignes ET les quantités. Deux exemplaires du même modèle ne font qu’une ligne."""
    lignes = frappe.db.sql("""
        select i.parent, i.item_code, i.start_date, i.sales_order, a.item_group,
               (select sum(s.qty) from `tabSales Order Item` s
                where s.parent = i.sales_order and s.item_code = i.item_code) as quantite
        from `tabMaintenance Schedule` m join `tabMaintenance Schedule Item` i on i.parent=m.name
        left join tabItem a on a.name=i.item_code
        where m.docstatus=1 and m.customer=%s order by m.name, i.idx""", (client,), as_dict=True)
    for ligne in lignes:
        ligne["famille"] = RC.famille_du_groupe_machine(ligne.item_group, fams)
    return lignes


def cible(lignes):
    machines = [i for i in lignes if i["famille"] in OSMOSEURS]
    if not machines:
        return None, "aucun osmoseur suivi"
    if len(machines) != 1 or machines[0].get("quantite") not in (None, 1):
        return None, "plusieurs osmoseurs"
    return machines[0], ""


def liaison(ms, fams=None, cache=None):
    """Relation locale, stable même si le client achète ensuite une autre machine.

    La décision de réunir deux fiches, elle, exige l’unicité dans TOUT le parc.
    """
    from customization_app.Maintenance import update_schedule as U

    items = getattr(ms, "items", None) or []
    codes = {getattr(i, "item_code", None) for i in items}
    accessoires = codes & ACCESSOIRES
    if not accessoires or not codes - ACCESSOIRES:
        return None, set()
    fams = fams or RC.config()["familles"]
    machines = [i for i in items if i.item_code not in ACCESSOIRES
                and U.famille_machine(U._item(i.item_code, cache), fams) in OSMOSEURS]
    if len(machines) != 1:
        return None, set()
    machine = machines[0]
    # Une installation sur laquelle les deux articles étaient déjà réunis par ERPNext
    # ne prouve rien si plusieurs machines étaient suivies à cette date.
    communs = {i.item_code for i in items if i.item_code in accessoires
               and i.sales_order and i.sales_order == machine.sales_order}
    if communs and getattr(ms, "customer", None) and ms.docstatus == 1:
        alors = [i for i in parc(ms.customer, fams)
                 if not i["start_date"] or not machine.start_date or getdate(i["start_date"]) <= getdate(machine.start_date)]
        if not cible(alors)[0]:
            accessoires -= communs
    return machine.item_code, accessoires


def ouvertes(ms, code):
    return sorted((r for r in ms.schedules if r.item_code == code and r.scheduled_date
                   and not r.actual_date and r.completion_status != "Fully Completed"),
                  key=lambda r: (getdate(r.scheduled_date), r.idx or 0))


def ajouter_visite(ms, article, visite):
    # Ni les marques de relance, ni les anciennes interventions ne sont des preuves sur la pièce.
    ms.append("schedules", {"item_code": article.item_code, "item_name": article.item_name,
                            "item_reference": article.name, "sales_person": visite.sales_person,
                            "scheduled_date": visite.scheduled_date, "completion_status": "Pending"})


def rattacher(ms, machine, item, debut, commande):
    """Après validation, sans régénérer le calendrier ERPNext ni rejouer l’installation."""
    code = item.get("item_code")
    if code not in ACCESSOIRES or any(i.item_code == code for i in ms.items):
        return False
    modele, = [i for i in ms.items if i.item_code == machine]
    visites = ouvertes(ms, machine)
    if not visites:
        raise ValueError(f"{ms.name} sans visite ouverte pour {machine}")
    ligne = ms.append("items", {"item_code": code, "item_name": item.get("item_name"),
                                "start_date": debut, "end_date": add_years(getdate(debut), 5),
                                "periodicity": modele.periodicity, "no_of_visits": modele.no_of_visits,
                                "sales_person": modele.sales_person, "sales_order": commande})
    # La table Articles est verrouillée après soumission. Dérogation locale à cet ajout seulement.
    # Frappe valide les liens item_reference avant d’insérer les enfants. Il faut donc que la
    # ligne existe déjà en base pour pouvoir lui rattacher ses dates dans la même transaction.
    ms.flags.sans_recalage = True
    ms.flags.ignore_validate_update_after_submit = True
    try:
        ms.save(ignore_permissions=True)
        ms.flags.ignore_validate_update_after_submit = False
        for visite in visites:
            ajouter_visite(ms, ligne, visite)
        ms.save(ignore_permissions=True)
    finally:
        ms.flags.sans_recalage = ms.flags.ignore_validate_update_after_submit = False
    return True


def synchroniser(ms, avant):
    """Rejouer les changements de la visite principale sur ses accessoires, y compris à la
    saisie manuelle et pour « Fait lui-même ». Les paires sont celles d’AVANT le décalage.
    """
    machine, codes = liaison(ms)
    if not codes or not avant:
        return
    actuelles = {r.name: r for r in ms.schedules if r.name}
    origine = ouvertes(avant, machine)
    champs = ("scheduled_date", "actual_date", "completion_status", "custom_sales_order")
    for code in sorted(codes):
        filles = ouvertes(avant, code)
        if [r.scheduled_date for r in filles] != [r.scheduled_date for r in origine]:
            # Ne jamais déduire une correspondance à partir du seul rang de deux anciens calendriers.
            continue
        for parent, fille in zip(origine, filles):
            if parent.name not in actuelles or fille.name not in actuelles:
                continue
            ref, ligne = actuelles[parent.name], actuelles[fille.name]
            if any(ref.get(k) != parent.get(k) for k in champs):
                for champ in champs:
                    setattr(ligne, champ, ref.get(champ))
