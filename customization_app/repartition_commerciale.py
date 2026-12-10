"""Portefeuilles des commerciaux sur les fiches des clients B2B actifs."""
import frappe
from frappe.utils import flt, now_datetime

from customization_app.clients_b2b import GROUPES_B2B, _commerciaux_employes, _geo_par_client, _guard, tournees_ouvertes
from customization_app.reglages_clients_b2b import _json, _noms


def _equipe(doc):
    return [{"nom": r.sales_person, "part": flt(r.allocated_percentage)} for r in doc.sales_team]


def _modifiable(doc):
    return bool(doc.docstatus == 0 and not doc.meta.get_field("sales_team").read_only
                and doc.has_permission("write") and doc.has_permlevel_access_to("sales_team", permission_type="write"))


def _remplacer_equipe(doc, commercial):
    # Un save complet de Customer synchronise aussi les coordonnées et le contact principal.
    # Seule la table sales_team change ici, avec version et horodatage de la fiche parente.
    doc.check_if_locked()
    doc.load_doc_before_save(raise_exception=True)
    doc.set("sales_team", [{"sales_person": commercial, "allocated_percentage": 100}])
    doc._action = "save"
    doc.validate_workflow()
    doc.update_child_table("sales_team")
    doc.modified, doc.modified_by = now_datetime(), frappe.session.user
    frappe.db.set_value("Customer", doc.name, {"modified": doc.modified, "modified_by": doc.modified_by},
                        update_modified=False)
    doc.save_version()
    frappe.clear_document_cache("Customer", doc.name)
    doc.notify_update()


@frappe.whitelist()
def tableau():
    _guard()
    clients = frappe.get_list("Customer", filters={"disabled": 0, "customer_group": ["in", GROUPES_B2B]},
                              pluck="name", order_by="customer_name, name", limit_page_length=0)
    geo = _geo_par_client(clients)
    lignes = []
    for client in clients:
        doc = frappe.get_doc("Customer", client)
        if not doc.has_permission("read") or not doc.has_permlevel_access_to("sales_team", permission_type="read"):
            continue
        lieu = geo.get(client, {})
        lignes.append({"client": client, "nom": doc.customer_name or client, "groupe": doc.customer_group,
                       "secteur": lieu.get("secteur") or "", "ville": lieu.get("ville") or "",
                       "equipe": _equipe(doc), "version": str(doc.modified), "modifiable": _modifiable(doc)})
    vendeurs = frappe.get_all("Sales Person", filters={"enabled": 1, "is_group": 0}, pluck="name",
                              order_by="name", limit_page_length=0)
    return {"lignes": lignes, "commerciaux": vendeurs, "tournees": tournees_ouvertes(),
            "commerciaux_employes": _commerciaux_employes()}


@frappe.whitelist(methods=["POST"])
def affecter(clients, commercial, versions):
    """Un commercial à 100 % sur chaque fiche confirmée ; le lot est indivisible."""
    _guard()
    noms = _noms(clients)
    versions = _json(versions)
    if not isinstance(versions, dict) or set(versions) != set(noms):
        frappe.throw("Actualisez la répartition avant de confirmer.", frappe.TimestampMismatchError)
    if not isinstance(commercial, str) or not commercial.strip():
        frappe.throw("Choisissez un commercial.")
    vendeur = frappe.db.get_value("Sales Person", commercial, ["enabled", "is_group"], as_dict=True, for_update=True)
    if not vendeur or not vendeur.enabled or vendeur.is_group:
        frappe.throw("Choisissez un commercial actif.")
    point = "affectation_" + frappe.generate_hash(length=10)
    frappe.db.savepoint(point)
    docs = []
    try:
        for nom in noms:
            doc = frappe.get_doc("Customer", nom, for_update=True)
            doc.check_permission("read")
            if not _modifiable(doc) or not doc.has_permlevel_access_to("sales_team", permission_type="read"):
                frappe.throw("Vous ne pouvez pas affecter ce client.", frappe.PermissionError)
            if doc.disabled or doc.customer_group not in GROUPES_B2B:
                frappe.throw("Cette sélection contient un client inactif ou hors B2B.")
            if str(doc.modified) != versions[nom]:
                frappe.throw("Une fiche sélectionnée a changé. Actualisez la répartition et vérifiez la sélection.",
                             frappe.TimestampMismatchError)
            docs.append(doc)
        nouvelle_equipe = [{"nom": commercial, "part": 100}]
        modifies = 0
        lignes = []
        for doc in docs:
            if _equipe(doc) != nouvelle_equipe:
                _remplacer_equipe(doc, commercial)
                modifies += 1
            lignes.append({"client": doc.name, "version": str(doc.modified), "equipe": _equipe(doc)})
        return {"modifies": modifies, "lignes": lignes}
    except Exception:
        frappe.db.rollback(save_point=point)
        for doc in docs:
            frappe.clear_document_cache("Customer", doc.name)
        raise
