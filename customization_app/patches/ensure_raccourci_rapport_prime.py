"""Le raccourci « Rapport Prime » QUITTE l'onglet Banque (07/12/2026).

Les primes vivent maintenant dans l'onglet « Primes » du Suivi d'activité (page suivi-activite,
voir customization_app.rapport_prime) ; l'ancienne page /app/rapport-prime n'est plus qu'un renvoi.
Ce module posait le raccourci à chaque migrate (after_migrate, hooks.py) : il le RETIRE désormais,
table `shortcuts` et bloc du champ `content`, au cas où un ancien banque.json le ramènerait.
Idempotent ; le nom du module est gardé pour ne pas toucher à hooks.py.

Même passage (after_migrate) : les valeurs de départ des nouvelles règles de « Config Prime »
(taux nouveau client pro, groupes, date de départ), posées une seule fois — rapport_prime.poser_defauts ; et
la liste de départ des pièces d'entretien consommables de « Regles Installation » — entretien_propose.poser_defauts ;
ses durées d'intervention par machine — duree_tache.poser_defauts.
"""

import json

import frappe

ESPACE = "Banque"
PAGE = "rapport-prime"
LIBELLE = "Rapport Prime"


def sans_le_raccourci(blocs: list[dict]) -> list[dict]:
    """PURE. Les blocs de l'espace, sans celui du raccourci."""
    return [b for b in blocs
            if not (b.get("type") == "shortcut" and (b.get("data") or {}).get("shortcut_name") == LIBELLE)]


def execute():
    from customization_app import duree_tache, entretien_propose, rapport_prime

    rapport_prime.poser_defauts()
    # 08/12/2026 : les groupes consommables (« Regles Installation ») — un entretien reste un entretien avec eux.
    entretien_propose.poser_defauts()
    # 08/12/2026 : ses durées d'intervention par machine (« Regles Installation » > Durées), si la table est vide.
    duree_tache.poser_defauts()
    frappe.db.commit()
    if not frappe.db.exists("Workspace", ESPACE):
        return
    espace = frappe.get_doc("Workspace", ESPACE)
    gardes = [s for s in (espace.shortcuts or []) if s.link_to != PAGE and s.label != LIBELLE]
    blocs = json.loads(espace.content or "[]")
    restants = sans_le_raccourci(blocs)
    if len(gardes) == len(espace.shortcuts or []) and len(restants) == len(blocs):
        return
    espace.set("shortcuts", gardes)
    espace.content = json.dumps(restants)
    espace.flags.ignore_permissions = True
    espace.save()
    frappe.clear_cache()
    frappe.db.commit()
