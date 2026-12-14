"""Photographie du seul catalogue transférable ; ni stock, ni écritures comptables."""
import json

import frappe
from frappe.model import data_fieldtypes, table_fields

from . import plan

FILE_FIELDS = {"file_name", "file_url", "is_private", "attached_to_doctype", "attached_to_name", "attached_to_field"}


def schema():
    result, links = {}, {}
    for dt in plan.DOCTYPES:
        # Les copies ouvertes avant la migration gardent leur schéma de départ.
        if dt == "Garantie Produit" and not frappe.db.exists("DocType", dt):
            continue
        meta = frappe.get_meta(dt)
        fields = []
        links[dt] = {"fields": [], "tables": {}}
        for df in meta.fields:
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
    return plan.digest(result), links


def document(doc):
    values = {"name": doc.name}
    for df in doc.meta.fields:
        if doc.doctype == "File" and df.fieldname not in FILE_FIELDS:
            continue
        if df.fieldtype == "Password" or df.get("is_virtual"):
            continue
        if df.fieldtype in table_fields:
            values[df.fieldname] = [document(row) for row in doc.get(df.fieldname) or []]
        elif df.fieldtype in data_fieldtypes:
            values[df.fieldname] = doc.get(df.fieldname)
    return plan.clean(json.loads(frappe.as_json(values)), doc.doctype)


def snapshot():
    fingerprint, links = schema()
    documents, identities = {}, {}
    for dt in links:
        documents[dt], identities[dt] = {}, {}
        filters = {"attached_to_doctype": "Item", "is_folder": 0} if dt == "File" else {}
        for name in frappe.get_all(dt, filters=filters, pluck="name", order_by="name"):
            doc = frappe.get_doc(dt, name)
            documents[dt][name] = document(doc)
            identities[dt][name] = str(doc.creation)
    return {"schema": fingerprint, "links": links, "documents": documents, "identities": identities}
