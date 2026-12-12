"""Réglage de l'optimisation des tournées : point de départ, journée, types déplaçables, serveur de distances."""

import frappe
from frappe import _
from frappe.model.document import Document


@frappe.whitelist()
def horaires_portail():
    """Aperçu du calcul. Aucune copie des heures du portail dans le Single."""
    from customization_app.tournee_optimisation import CONFIG, _employes_rdv, _hm, _horaires_rdv

    frappe.has_permission(CONFIG, "read", throw=True)
    h = _horaires_rdv()
    return {"debut": _hm(h["debut"]), "premiere": _hm(h["premiere"]), "fin_visites": _hm(h["fin_visites"]),
            "pause": [_hm(m) for m in h["pause"]] if h["pause"] else None, "employes": sorted(_employes_rdv())}


class ConfigOptimisationTournees(Document):
    def validate(self):
        from customization_app.tournee_optimisation import _minutes, resoudre_lien
        from customization_app.geocodage_adresses import url_nominatim

        try:
            url_nominatim(self.get("nominatim_prive_url"))
        except ValueError as e:
            frappe.throw(str(e))

        if self.depot_lien and not (self.depot_latitude and self.depot_longitude):
            c = resoudre_lien(self.depot_lien)
            if not c:
                frappe.throw(_("Le lien du Magasin ne donne pas de coordonnées : collez un lien Google Maps ouvert sur le lieu."))
            self.depot_latitude, self.depot_longitude = c
        for r in self.get("departs") or []:
            if r.lien and not (r.latitude and r.longitude):
                c = resoudre_lien(r.lien)
                if not c:
                    frappe.throw(_("Point de départ de {0} : le lien ne donne pas de coordonnées.").format(r.employe))
                r.latitude, r.longitude = c
        if self.heure_debut and self.heure_fin and _minutes(self.heure_debut, 0) >= _minutes(self.heure_fin, 0):
            frappe.throw(_("La fin de journée doit suivre son début."))
