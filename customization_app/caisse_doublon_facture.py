"""Indices de double saisie, indépendants du nom lu pour le fournisseur.

Une écriture manuelle peut ne porter le numéro que sur ses scans. Une DAP
peut n’indiquer que le solde. Ne jamais confondre ces indices avec la clé
fournisseur + numéro de caisse_depenses.facture_deja_saisie.
"""
import hashlib
import json
import re
from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import flt, get_absolute_url, getdate

from customization_app import caisse_depenses as C


FENETRE_JOURS = 30


class DoublonFacturePossible(frappe.ValidationError):
    """La caisse doit présenter les pièces et attendre un choix explicite."""


def verifier(type_depense, montant, numero, date_facture, fournisseur, supplier, matricule,
             confirmation, reprise=None):
    """Avant toute écriture, y compris avant d’annuler ou de défaire une saisie."""
    if type_depense not in C.TYPES_PAIEMENT_NET:
        return
    reprise = reprise or {}
    numero = str(numero or "").strip()
    if numero:
        connu = (supplier if supplier and frappe.db.exists("Supplier", supplier)
                 else C._rapprocher_fournisseur(fournisseur, matricule).get("certain"))
        deja = C.facture_deja_saisie(numero, supplier=connu, fournisseur=fournisseur,
                                     sauf_fiche=reprise.get("fiche"), sauf_ecriture=reprise.get("origine"),
                                     exclure=reprise.get("exclure", ()))
        if deja:
            frappe.throw(C.message_doublon(deja, fournisseur, numero), title=_("Facture déjà saisie"))

    montant = flt(montant, 3)
    pieces = rechercher(numero, montant, date_facture, jours=FENETRE_JOURS, reprise=reprise)
    if not pieces:
        return
    # Une confirmation ne vaut que pour la saisie et les pièces montrées. En cas de
    # nouvelle correspondance entre les deux clics, demander de vérifier à nouveau.
    contexte = [type_depense, montant, numero, str(date_facture or ""), fournisseur, supplier,
                matricule, reprise.get("origine"), pieces]
    empreinte = hashlib.sha256(json.dumps(contexte, sort_keys=True).encode()).hexdigest()
    if confirmation != empreinte:
        frappe.local.response["doublon_facture"] = {"pieces": pieces, "empreinte": empreinte}
        frappe.throw(_("Cette facture a peut-être déjà été saisie. Vérifiez les pièces avant de continuer."),
                     title=_("Doublon possible"), exc=DoublonFacturePossible)


def _motif_numero(numero):
    """Un numéro entier, même dans « Fac N° 037835 - … », jamais une partie d’un autre numéro."""
    cle = C.cle_numero_facture(numero)
    if not cle:
        return None
    # Seuls des chiffres et lettres ASCII subsistent dans la clé. Les séparateurs
    # de la référence peuvent différer entre la photo et le nom donné au scan.
    corps = r"[-./_ \t]*".join(cle)
    return re.compile(r"(?<![A-Z0-9])0*" + corps + r"(?![A-Z0-9])")


def _indices_ecritures(lignes, numero):
    """Une seule réponse par écriture, même quand chaque page porte le numéro."""
    motif = _motif_numero(numero)
    pieces = {}
    for ligne in lignes:
        indices = set()
        if motif:
            for champ, indice in (("user_remark", "remarque"), ("remark", "remarque"),
                                  ("cheque_no", "reference"), ("file_name", "fichier")):
                texte = ligne.get(champ) or ""
                if champ == "file_name":
                    # Les scans nommés automatiquement « facture-ACC-JV-… »
                    # contiennent le numéro de l’écriture elle-même.
                    texte = texte.replace(ligne["name"], "")
                if motif.search(C._sans_accents(texte).upper()):
                    indices.add(indice)
        # Hors caisse, la simple présélection SQL du texte n’est pas une preuve.
        caisse = (ligne.get("cheque_no") or "").startswith((C.PREFIXE_CAISSE.rstrip(), C.PREFIXE_A_PAYER.rstrip()))
        if ligne["meme_ttc"] and (indices or caisse):
            indices.add("ttc")
        if indices:
            piece = pieces.setdefault(ligne["name"], {
                "doctype": "Journal Entry", "name": ligne["name"], "jour": ligne["jour"],
                "montant": ligne["montant"], "indices": set()})
            piece["indices"].update(indices)
    return pieces


def _rapprocher(ecritures, factures, numero):
    """Regrouper les preuves et ne transmettre ni les remarques ni les noms de fichiers."""
    pieces = _indices_ecritures(ecritures, numero)
    achats = {f.get("purchase_invoice") for f in factures if f.get("purchase_invoice")}
    autres = []
    for facture in factures:
        if facture["doctype"] == "Purchase Invoice" and facture["name"] in achats:
            continue
        # La fiche et l’écriture peuvent désigner le même achat. Conserver
        # le lien vers l’écriture si son scan ou sa référence a été reconnu.
        je = pieces.get(facture.get("journal_entry"))
        if je and "ttc" in je["indices"]:
            continue
        autres.append(dict(facture, indices={"ttc"}))
    resultat = [
        {"doctype": p["doctype"], "name": p["name"], "jour": str(p["jour"]),
         "lien": get_absolute_url(p["doctype"], p["name"]),
         "montant": float(p["montant"]), "indices": sorted(p["indices"])}
        for p in (*pieces.values(), *autres)
    ]
    return sorted(resultat, key=lambda p: (-len(p["indices"]), p["indices"] == ["ttc"], p["doctype"], p["name"]))


def rechercher(numero, montant, date_facture, *, jours, reprise=None):
    """Lecture seule. Fenêtre inclusive autour de la date de facture, indicateur de numéro indépendant.

    Montant TTC déjà arrondi au millime par la caisse. Sans date lue, seul le numéro
    est vérifiable. En correction, ignorer les pièces remplacées.
    """
    cle = C.cle_numero_facture(numero)
    jour = getdate(date_facture) if date_facture else None
    if not (cle or jour):
        return []
    reprise = reprise or {}
    ecart = timedelta(days=jours)
    params = {
        "debut": jour - ecart if jour else None, "fin": jour + ecart if jour else None,
        "montant": montant, "societe": C.COMPANY,
        "caisse": C.PREFIXE_CAISSE.rstrip() + "%", "dette": C.PREFIXE_A_PAYER.rstrip() + "%",
        "origine": reprise.get("origine") or "", "fiche": reprise.get("fiche") or "",
        "depense": reprise.get("depense") or "",
        # Présélection large. Seul le motif complet confirme la présence du numéro.
        "numero": "%" + "%".join(cle) + "%" if cle else None,
    }
    ecritures = frappe.db.sql("""
        select j.name, j.posting_date as jour, j.total_debit as montant,
               j.user_remark, j.remark, j.cheque_no, f.file_name,
               (j.posting_date between %(debut)s and %(fin)s
                and round(j.total_debit, 3) = %(montant)s) as meme_ttc
          from `tabJournal Entry` j
          left join `tabFile` f on f.attached_to_doctype = 'Journal Entry'
              and f.attached_to_name = j.name and f.file_name like %(numero)s
         where j.company = %(societe)s and j.docstatus = 1 and j.name != %(origine)s
           and ((j.posting_date between %(debut)s and %(fin)s and round(j.total_debit, 3) = %(montant)s
                 and (j.cheque_no like %(caisse)s or j.cheque_no like %(dette)s))
                or j.user_remark like %(numero)s or j.remark like %(numero)s
                or j.cheque_no like %(numero)s or f.file_name is not null)
    """, params, as_dict=True)
    factures = frappe.db.sql("""
        select 'Depense A Payer' as doctype, d.name, d.journal_entry, null as purchase_invoice,
               coalesce(d.date_facture, j.posting_date, date(d.creation)) as jour,
               coalesce(j.total_debit, d.montant) as montant
          from `tabDepense A Payer` d
          left join `tabJournal Entry` j on j.name = d.journal_entry
         where d.docstatus < 2 and d.name != %(depense)s
           and (j.name is null or (j.docstatus = 1 and j.company = %(societe)s and j.name != %(origine)s))
           and coalesce(d.date_facture, j.posting_date, date(d.creation)) between %(debut)s and %(fin)s
           and round(coalesce(j.total_debit, d.montant), 3) = %(montant)s
        union all
        select 'Facture Achat a Saisir', f.name, f.journal_entry, f.purchase_invoice,
               coalesce(f.date_facture, date(f.creation)), f.montant
          from `tabFacture Achat a Saisir` f
         where f.docstatus < 2 and f.name != %(fiche)s
           and (%(origine)s = '' or coalesce(f.journal_entry, '') != %(origine)s)
           and coalesce(f.date_facture, date(f.creation)) between %(debut)s and %(fin)s
           and round(f.montant, 3) = %(montant)s
        union all
        select 'Purchase Invoice', p.name, null, null, coalesce(p.bill_date, p.posting_date), p.grand_total
          from `tabPurchase Invoice` p
         where p.company = %(societe)s and p.docstatus < 2 and p.is_return = 0 and p.currency = 'TND'
           and coalesce(p.bill_date, p.posting_date) between %(debut)s and %(fin)s
           and round(p.grand_total, 3) = %(montant)s
    """, params, as_dict=True) if jour else []
    # Refaire peut aussi supprimer une part stock ou un brouillon d’achat et
    # rouvrir des BL. Les retirer avant de regrouper les pièces liées.
    exclure = reprise.get("exclure")
    if exclure:
        ecritures = [j for j in ecritures if ("Journal Entry", j["name"]) not in exclure]
        factures = [f for f in factures if (f["doctype"], f["name"]) not in exclure]
    return _rapprocher(ecritures, factures, numero)
