"""Dépendances du catalogue, y compris les liens que delete_doc autoriserait à détacher."""
from unittest.mock import patch

import frappe
from frappe.model.dynamic_links import get_dynamic_links
from frappe.model.rename_doc import get_link_fields


def outgoing(dt, values):
    if dt == "File" and values.get("attached_to_doctype") and values.get("attached_to_name"):
        yield values["attached_to_doctype"], values["attached_to_name"]
    for df in frappe.get_meta(dt).fields:
        value = values.get(df.fieldname)
        if df.fieldtype == "Link" and value:
            yield df.options, value
        elif df.fieldtype == "Dynamic Link" and value and values.get(df.options):
            yield values[df.options], value
        elif df.fieldtype in {"Table", "Table MultiSelect"}:
            for row in value or []:
                yield from outgoing(df.options, row)


def _incoming(dt, name):
    for field in get_link_fields(dt):
        yield field["parent"], {field["fieldname"]: name}
    for field in get_dynamic_links():
        yield field.parent, {field.options: dt, field.fieldname: name}
    yield "File", {"attached_to_doctype": dt, "attached_to_name": name}
    if dt != "File":
        return
    url = frappe.db.get_value("File", name, "file_url")
    if url:
        attach_types = ["in", ["Attach", "Attach Image"]]
        for table, parent in (("DocField", "parent"), ("Custom Field", "dt")):
            for ref, field in frappe.get_all(table, filters={"fieldtype": attach_types},
                                              fields=[parent, "fieldname"], as_list=True):
                yield ref, {field: url}
        for ref, field in frappe.get_all("Property Setter", filters={"property": "fieldtype", "value": attach_types},
                                         fields=["doc_type", "field_name"], as_list=True):
            yield ref, {field: url}


def obstacle(dt, name, publication_comment=None, lock=False, projected=None):
    """Le commentaire de traçabilité du reçu est identifié à l'insertion. Toute autre référence bloque."""
    for ref, filters in _incoming(dt, name):
        meta = frappe.get_meta(ref)
        if meta.is_virtual:
            continue
        if meta.issingle:
            values = frappe.db.get_singles_dict(ref, for_update=lock)
            if all(values.get(field) == value for field, value in filters.items()):
                return ref
        elif all(frappe.db.has_column(ref, field) for field in filters):
            excluded = {n for (t, n), previous in (projected or {}).items() if t == ref
                        and (previous is None or any(previous.get(k) != v for k, v in filters.items()))}
            if ref == dt:
                excluded.add(name)
            if ref == "Comment" and publication_comment:
                excluded.update([publication_comment] if isinstance(publication_comment, str) else publication_comment)
            if excluded:
                filters = dict(filters, name=["!=", next(iter(excluded))] if len(excluded) == 1
                               else ["not in", sorted(excluded)])
            found = frappe.db.get_value(ref, filters, "name", for_update=lock, order_by="name")
            if found:
                return f"{ref} {found}"
    return ""


def delete_unreferenced(dt, name, publication_comment=None):
    from .publication import _fail
    reason = obstacle(dt, name, publication_comment, lock=True)
    if reason:
        _fail(f"Suppression de {dt} {name} bloquée par {reason}.")
    if dt == "File":
        from frappe.core.doctype.file.file import File
        # Frappe efface normalement le blob dans on_trash, avant la fin de la transaction.
        remove = File._delete_file_on_disk
        with patch.object(File, "_delete_file_on_disk", lambda doc: frappe.db.after_commit.add(lambda: remove(doc))):
            frappe.delete_doc(dt, name, ignore_missing=False)
    else:
        frappe.delete_doc(dt, name, ignore_missing=False)
