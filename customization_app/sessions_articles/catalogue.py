"""Photographie du seul catalogue transférable ; ni stock, ni écritures comptables."""
import json

import frappe
from frappe.model import data_fieldtypes, table_fields

from . import plan

PIECES = ("Item", "Document Produit", "Dossier Produit")
SUIVI_DOSSIER = {"etat_traitement", "progression", "message_traitement", "token_traitement",
                 "debut_traitement", "utilisateur_traitement"}

# La file des PDF de l’agent appartient au site. Ne pas la rejouer lors d’une publication
# ou d’une annulation, ni invalider les signatures des copies ouvertes avant ces champs.
SUIVI_PDF = {"pdf_agent_demande_par", "pdf_agent_erreur", "pdf_agent_pages"}

# Recalculé depuis les deux JSON immuables. Ce cache ne modifie ni une copie
# déjà ouverte ni le reçu utilisé pour son annulation.
CHAMPS_LOCAUX_DOCUMENT = SUIVI_PDF | {"empreintes_domaines"}

FILE_FIELDS = {"file_name", "file_url", "is_private", "attached_to_doctype", "attached_to_name", "attached_to_field"}


def schema(avec_medias=True, attendu=None):
    result, links = {}, {}
    for dt in plan.DOCTYPES:
        if not avec_medias and dt in {"Dossier Produit", "Document Produit"}:
            continue
        # Les copies ouvertes avant la migration gardent leur schéma de départ.
        if dt in {"Garantie Produit", "Dossier Produit", "Document Produit"} and not frappe.db.exists("DocType", dt):
            continue
        meta = frappe.get_meta(dt)
        fields = []
        links[dt] = {"fields": [], "tables": {}}
        for df in meta.fields:
            if dt == "Document Produit" and df.fieldname in CHAMPS_LOCAUX_DOCUMENT:
                continue
            if df.fieldtype == "Password" or df.get("is_virtual"):
                continue
            if df.fieldtype in table_fields:
                child = frappe.get_meta(df.options)
                fields.append([df.fieldname, df.fieldtype, df.options,
                               [[f.fieldname, f.fieldtype, f.options] for f in child.fields
                                if f.fieldtype in data_fieldtypes and f.fieldtype != "Password"]])
                links[dt]["tables"][df.fieldname] = [f.fieldname for f in child.fields if f.fieldtype == "Link" and f.options == "Item"]
            elif df.fieldtype in data_fieldtypes:
                fields.append([df.fieldname, df.fieldtype, df.options])
                if df.fieldtype == "Link" and df.options == "Item":
                    links[dt]["fields"].append(df.fieldname)
        result[dt] = fields
        if dt == "File":
            links[dt]["fields"].append("attached_to_name")
    signature = plan.digest(result)
    if attendu and signature != attendu and "Dossier Produit" in result:
        # Reconstituer uniquement les deux schémas historiques, dans l’ordre inverse des migrations.
        ancien = result["Dossier Produit"]
        for cle in ("format_manuel", "format_fiche"):
            ancien = [df for df in ancien if df != [cle, "Link", "Format Fiche"]]
            if plan.digest({**result, "Dossier Produit": ancien}) == attendu:
                signature = attendu
                break
    return signature, links


def document(doc):
    values = {"name": doc.name}
    for df in doc.meta.fields:
        if doc.doctype == "Document Produit" and df.fieldname in CHAMPS_LOCAUX_DOCUMENT:
            continue
        if doc.doctype == "Dossier Produit" and df.fieldname in SUIVI_DOSSIER:
            continue
        if doc.doctype == "File" and df.fieldname not in FILE_FIELDS:
            continue
        if df.fieldtype == "Password" or df.get("is_virtual"):
            continue
        if df.fieldtype in table_fields:
            values[df.fieldname] = [document(row) for row in doc.get(df.fieldname) or []]
        elif df.fieldtype in data_fieldtypes:
            values[df.fieldname] = doc.get(df.fieldname)
    return plan.clean(json.loads(frappe.as_json(values)), doc.doctype)


def snapshot(avec_medias=True):
    fingerprint, links = schema(avec_medias)
    documents, identities = {}, {}
    for dt in links:
        documents[dt], identities[dt] = {}, {}
        filters = {"attached_to_doctype": ["in", PIECES if avec_medias else ("Item",)], "is_folder": 0} if dt == "File" else {}
        for name in frappe.get_all(dt, filters=filters, pluck="name", order_by="name"):
            doc = frappe.get_doc(dt, name)
            documents[dt][name] = document(doc)
            identities[dt][name] = str(doc.creation)
    return {"schema": fingerprint, "links": links, "documents": documents, "identities": identities}
