"""Règles de livraison : un seul réglage pour les commandes ERPNext et le site (customization_app.frais_livraison)."""

import frappe
from frappe.model.document import Document

# Ce que le site reçoit : un changement de l'un d'eux fait monter la version.
CHAMPS_ENVOYES = ("frais_normal", "seuil_reduction", "frais_reduit", "seuil_gratuite", "seuil_lourd_kg", "lourd_forfait",
                  "lourd_kg_inclus", "lourd_prix_kg_sup", "volumineux_forfait", "article_km", "article_livraison",
                  "liste_prix_site", "installation_montant")


def _empreinte(doc) -> tuple:
    if not doc:
        return ()
    return (tuple(str(doc.get(c)) for c in CHAMPS_ENVOYES),
            tuple((v.gouvernorat, v.ville, v.secteur, v.km) for v in doc.get("villes") or []))


class ReglesLivraison(Document):
    def validate(self):
        self.synchroniser_villes()
        if _empreinte(self) != _empreinte(self.get_doc_before_save()):
            self.version = (self.version or 0) + 1

    def synchroniser_villes(self):
        """La table suit `sectorisation.VILLES_PAR_GOUVERNORAT` (la sectorisation des adresses) : villes ajoutées,
        secteur remis à jour, ville disparue retirée. Les km déjà mesurés ou saisis restent."""
        from customization_app.sectorisation import VILLES_PAR_GOUVERNORAT

        presentes = {(v.gouvernorat, v.ville): v for v in self.get("villes") or []}
        lignes = []
        for g, villes in VILLES_PAR_GOUVERNORAT.items():
            for ville, secteur in villes.items():
                v = presentes.get((g, ville))
                if v is None:
                    v = frappe.new_doc("Regle Livraison Ville", parent_doc=self, parentfield="villes")
                    v.update({"gouvernorat": g, "ville": ville})
                v.secteur = secteur
                if v.km and not v.source:
                    v.source = "Saisi à la main"
                lignes.append(v)
        self.set("villes", lignes)
        for i, v in enumerate(self.villes, 1):
            v.idx = i

    def on_update(self):
        if self.envoi_actif and not frappe.flags.in_patch and not frappe.flags.in_migrate:
            frappe.enqueue("customization_app.frais_livraison.envoyer_au_site", queue="short",
                           enqueue_after_commit=True, job_id="frais_livraison_envoi", deduplicate=True)
