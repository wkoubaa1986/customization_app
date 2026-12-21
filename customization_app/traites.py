"""Préparation des traites de caisse. Seul « Retenir » écrit sur la fiche concernée."""

import base64
import json
import re

import frappe
from frappe.contacts.doctype.address.address import get_default_address
from frappe.rate_limiter import rate_limit
from frappe.utils import nowdate
from frappe.utils.password import get_decrypted_password, set_encrypted_password

from customization_app import caisse_depenses as depenses
from customization_app import caisse_encaissement_dettes as encaissements
from customization_app import traites_impression as impression
from customization_app import traites_rib


VENTES = ("Sales Order", "Sales Invoice")
SOURCES_CLIENT = (*VENTES, "client")
CHAMP_CLIENT = "aw_domiciliation_traites"


def _objet(valeur):
    if isinstance(valeur, str):
        try:
            valeur = json.loads(valeur)
        except ValueError:
            frappe.throw("Données de traite illisibles.")
    if not isinstance(valeur, dict):
        frappe.throw("Données de traite manquantes.")
    return valeur


def _source_client(source):
    """Vente enregistrée ou client choisi en caisse, y compris sans dette."""
    frappe.only_for(encaissements.ROLES)
    nom = source.get("nom")
    if source.get("type") not in SOURCES_CLIENT or not isinstance(nom, str) or not nom.strip():
        frappe.throw("Choisissez un client, une commande ou une facture de vente enregistrée.")
    vente = None
    if source["type"] in VENTES:
        vente = frappe.get_doc(source["type"], nom)
        vente.check_permission("read")
        if vente.docstatus == 2 or vente.get("is_return") or not vente.customer:
            frappe.throw("Choisissez une vente active hors avoir.")
        if vente.currency != "TND" or vente.company != depenses.COMPANY:
            frappe.throw("Vérifiez la société et la devise de la vente (TND).")
        nom = vente.customer
    client = frappe.get_doc("Customer", nom)
    client.check_permission("read")
    if vente is None:
        if client.disabled:
            frappe.throw("Choisissez un client actif.")
        devise = frappe.db.get_value("Company", depenses.COMPANY, "default_currency")
        if devise != "TND" or (client.default_currency or devise) != "TND":
            frappe.throw("Vérifiez la devise de la société et du client (TND).")
    return vente, client


def _reste(vente):
    """La caisse connaît les dettes que les avances ERPNext ont déjà couvertes."""
    if vente.doctype == "Sales Invoice":
        if vente.docstatus == 1:
            return vente.outstanding_amount
        avance = (vente.total_advance or 0) + (vente.paid_amount or 0)
    else:
        if vente.docstatus == 1:
            from customization_app.facture_demandee import reste_du

            dette = reste_du(vente.name)
            if dette > 0:
                return dette
            if vente.per_billed:
                # Ne pas proposer à nouveau un montant transféré sur facture.
                return None
        avance = vente.advance_paid or 0
    return (vente.rounded_total or vente.grand_total or 0) - avance


def _adresse(doctype, nom, adresse=None):
    adresse = adresse or get_default_address(doctype, nom)
    if not adresse:
        return "", ""
    champs = ["address_line1", "address_line2", "pincode", "city"]
    lieu = frappe.db.get_value("Address", adresse, champs, as_dict=True) or {}
    return " ".join(lieu.get(c) for c in champs if lieu.get(c)), lieu.get("city") or ""


def _rib_compte(compte):
    """Un IBAN tunisien peut aussi porter le RIB si le n° de compte est abrégé."""
    iban = re.sub(r"\s", "", compte.get("iban") or "").upper()
    candidats = [compte.get("bank_account_no")]
    if re.fullmatch("TN[0-9]{22}", iban):
        candidats.append(iban[4:])
    for candidat in candidats:
        try:
            return "".join(impression.decouper_rib(candidat))
        except ValueError:
            continue
    return ""


def _compte_emission(banque, verrouiller=False):
    """La caisse désigne la banque. Le serveur seul résout la fiche de la société."""
    if banque not in depenses.BANQUES_SOCIETE:
        frappe.throw("Choisissez la banque de chaque traite, Zitouna ou BIAT.")
    filtres = {"company": depenses.COMPANY, "account": depenses.compte_banque(banque),
               "is_company_account": 1, "disabled": 0}
    nom = frappe.db.get_value("Bank Account", filtres, "name", for_update=verrouiller)
    if not nom:
        return None
    fiche = frappe.get_doc("Bank Account", nom, for_update=verrouiller)
    if (any(fiche.get(k) != v for k, v in filtres.items())
            or depenses.banque_societe(fiche.bank) != banque):
        frappe.throw("La fiche du compte ne correspond pas à la banque choisie.")
    return fiche


def _ordres(noms):
    if (not isinstance(noms, list) or not 1 <= len(noms) <= impression.MAX_PAGES
            or not all(isinstance(n, str) and n for n in noms) or len(set(noms)) != len(noms)):
        frappe.throw("Vérifiez la sélection de traites, sans doublon.")
    actifs = {t["ordre"]: t for t in depenses.traites_en_attente() if t["etat"] != depenses.TRAITE_A_RETIRER}
    if any(n not in actifs for n in noms):
        frappe.throw("Une traite a été retirée, annulée ou débitée. Actualisez la liste.")
    fournisseur = actifs[noms[0]]["fournisseur"]
    if any(actifs[n]["fournisseur"] != fournisseur for n in noms) or (not fournisseur and len(noms) > 1):
        frappe.throw("Choisissez les traites d’un seul fournisseur.")
    banque = actifs[noms[0]]["banque"]
    if any(actifs[n]["banque"] != banque for n in noms):
        frappe.throw("Choisissez les traites d’une seule banque.")
    lignes = [{"creation": str(t["emise_le"]), "montant": t["montant"],
               "echeance": str(t["echeance"]), "numero": t["numero"]} for t in (actifs[n] for n in noms)]
    return fournisseur, lignes, banque


def _emission(source):
    frappe.only_for(depenses.ROLES)
    if source.get("type") == "ordres":
        return _ordres(source.get("ordres"))
    if source.get("type") != "fournisseur" or not isinstance(source.get("nom"), str):
        frappe.throw("Ouvrez le règlement d’un fournisseur.")
    return source["nom"], [], source.get("banque")


def _banques_clients():
    reglage = frappe.get_cached_doc("Config Caisse").get("banques_traites_clients")
    return (reglage or "").splitlines() or encaissements.banques()


@frappe.whitelist(methods=["POST"])
def preparer(source):
    source = _objet(source)
    if source.get("type") in SOURCES_CLIENT:
        vente, client = _source_client(source)
        adresse, _ = _adresse("Customer", client.name, vente.customer_address if vente else None)
        memoire = get_decrypted_password("Customer", client.name, CHAMP_CLIENT, raise_exception=False)
        compte = json.loads(memoire) if memoire else {"rib": "", "banque": ""}
        # La caisse a déjà chargé les dettes. Sa proposition reste locale jusqu’au PDF.
        reste = _reste(vente) if vente else None
        echeance = str(vente.get("due_date") or vente.get("delivery_date") or "") if vente else ""
        lignes = [{"montant": round(reste, 3) if reste and reste > 0 else "",
                   "echeance": echeance if echeance >= nowdate() else ""}]
        infos = dict(tire=client.customer_name, beneficiaire=depenses.COMPANY, adresse=adresse,
                     client=client.name, peut_retenir=client.has_permission("write"), banques=_banques_clients(),
                     rib=compte["rib"], banque=compte["banque"], agence=compte.get("agence", ""))
    else:
        fournisseur, lignes, banque = _emission(source)
        nom = frappe.db.get_value("Supplier", fournisseur, "supplier_name") if fournisseur else ""
        fiche = _compte_emission(banque)
        rib = _rib_compte(fiche or {})
        infos = dict(tire=depenses.COMPANY, beneficiaire=nom or fournisseur, adresse="", rib=rib,
                     banque=banque, agence=(fiche.branch_code or "") if fiche else "",
                     peut_retenir=bool(fiche and not rib and fiche.has_permission("write")))
    _, ville = _adresse("Company", depenses.COMPANY)
    return dict(infos, lieu=ville, creation=nowdate(), lignes=lignes, max_pages=impression.MAX_PAGES)


def _verifier_client(source, identifiant):
    _, client = _source_client(source)
    if identifiant != client.name:
        frappe.throw("Le client a changé. Rouvrez la fenêtre.")
    return client


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=30, seconds=60)
def lire_rib(source, client, photo):
    """La lecture propose des champs à vérifier. Seule l'action Retenir enregistre le RIB."""
    _verifier_client(_objet(source), client)
    return traites_rib.lire(photo, _banques_clients())


def _domiciliation_client(banque, agence):
    """Les anciennes fiches portent la domiciliation entière dans « banque »."""
    if not isinstance(banque, str) or not banque.strip():
        frappe.throw("Choisissez la banque du client.")
    if not isinstance(agence, str):
        frappe.throw("Vérifiez l’agence du client.")
    banque, agence = banque.strip(), agence.strip()
    libelle = f"{banque} {agence}".strip()
    if len(libelle) > 140 or not libelle.isprintable():
        frappe.throw("Limitez la banque et l’agence du client à 140 caractères sur une ligne.")
    return banque, agence


@frappe.whitelist(methods=["POST"])
def retenir(source, client, rib, banque, agence=""):
    """Action volontaire séparée du PDF. Aucune modification du compte comptable par défaut."""
    fiche = _verifier_client(_objet(source), client)
    fiche.check_permission("write")
    try:
        rib = "".join(impression.decouper_rib(rib))
    except ValueError as exc:
        frappe.throw(str(exc))
    banque, agence = _domiciliation_client(banque, agence)
    contenu = json.dumps({"rib": rib, "banque": banque, "agence": agence}, ensure_ascii=False)
    set_encrypted_password("Customer", fiche.name, contenu, CHAMP_CLIENT)
    return True


@frappe.whitelist(methods=["POST"])
def retenir_compte(source, banque, rib, agence):
    """Complète une fiche sans RIB valide. Un autre tirage a pu la renseigner depuis."""
    _, _, choisie = _emission(_objet(source))
    if not isinstance(banque, str) or depenses.banque_societe(banque) != choisie:
        frappe.throw("La banque d’émission a changé. Rouvrez la fenêtre.")
    fiche = _compte_emission(choisie, verrouiller=True)
    if not fiche:
        frappe.throw("Aucun compte bancaire actif pour cette banque.")
    fiche.check_permission("write")
    if _rib_compte(fiche):
        frappe.throw("Le compte possède déjà un RIB valide. Rouvrez la fenêtre.")
    if not isinstance(agence, str) or not 1 <= len(agence.strip()) <= 140 or not agence.strip().isprintable():
        frappe.throw("Précisez l’agence du compte bancaire.")
    try:
        fiche.bank_account_no = "".join(impression.decouper_rib(rib))
    except ValueError as exc:
        frappe.throw(str(exc))
    fiche.branch_code = agence.strip()
    fiche.save()
    return True


@frappe.whitelist(methods=["POST"])
def imprimer(source, donnees):
    """L’aperçu et le tirage sont issus du même PDF. Ni fichier joint ni mouvement de caisse."""
    source, donnees = _objet(source), dict(_objet(donnees))
    lignes = donnees.get("lignes")
    if source.get("type") in SOURCES_CLIENT:
        _verifier_client(source, donnees.get("client"))
        donnees["beneficiaire"] = depenses.COMPANY
        banque, agence = _domiciliation_client(donnees.get("banque"), donnees.get("agence", ""))
        donnees["banque"] = f"{banque} {agence}".strip()
    else:
        fournisseur, en_attente, banque = _emission(source)
        if donnees.get("banque") != banque:
            frappe.throw("La banque d’émission a changé. Rouvrez la fenêtre.")
        if en_attente:
            # La date de création est imprimée sur le papier seulement.
            if not isinstance(lignes, list) or len(lignes) != len(en_attente) or any(
                    not isinstance(l, dict) or dict(l, creation=attendue["creation"]) != attendue
                    for l, attendue in zip(lignes, en_attente)):
                frappe.throw("La série ne correspond plus aux ordres en attente. Actualisez la liste.")
            donnees.pop("creation", None)
            if fournisseur:
                nom = frappe.db.get_value("Supplier", fournisseur, "supplier_name") or fournisseur
                if donnees.get("beneficiaire") != nom:
                    frappe.throw("Le bénéficiaire a changé. Actualisez la liste.")
        fiche = _compte_emission(banque)
        rib = _rib_compte(fiche or {})
        agence = str(donnees.get("agence") or "").strip()
        if donnees.get("saisie_manuelle") is True:
            # La correction ne concerne que le papier. L'ordre conserve sa banque et son compte.
            if rib:
                try:
                    code_banque = impression.decouper_rib(donnees.get("rib"))[0]
                except ValueError as exc:
                    frappe.throw(str(exc))
                if code_banque != rib[:2]:
                    frappe.throw("Le RIB saisi ne correspond pas à la banque choisie pour le règlement.")
        else:
            if rib and donnees.get("rib") != rib:
                frappe.throw("Le RIB du compte d’émission a changé. Rouvrez la fenêtre.")
            if rib and fiche.branch_code and agence != fiche.branch_code.strip():
                frappe.throw("L’agence du compte d’émission a changé. Rouvrez la fenêtre.")
        libelle = donnees.get("nom_banque_imprime", banque)
        if (not isinstance(libelle, str) or len(libelle) > 140 or not libelle.isprintable()
                or depenses.banque_societe(libelle) != banque):
            frappe.throw("Le nom imprimé doit correspondre à la banque choisie pour le règlement.")
        donnees["banque"] = f"{libelle} {agence}".strip()
    if source["type"] != "ordres":
        if not isinstance(lignes, list) or not all(isinstance(l, dict) for l in lignes):
            frappe.throw("Vérifiez les lignes de la série.")
        lignes = [{"montant": l.get("montant"), "echeance": l.get("echeance")} for l in lignes]
    try:
        pdf, apercus = impression.generer(donnees, lignes)
        largeur, hauteur = impression.dimensions_papier(donnees)
    except ValueError as exc:
        frappe.throw(str(exc))
    return {"pdf": base64.b64encode(pdf).decode("ascii"),
            "apercus": [base64.b64encode(image).decode("ascii") for image in apercus],
            "largeur_mm": largeur, "hauteur_mm": hauteur}
