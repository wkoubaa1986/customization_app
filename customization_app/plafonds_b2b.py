"""Plafonds de dette livrée B2B : calcul roulant, remplacement manuel et état courant."""
from __future__ import annotations
from collections import defaultdict
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_HALF_UP
import json
import frappe
from frappe.utils import add_days, cint, getdate, nowdate, flt
from customization_app.clients_b2b import GROUPES_B2B, ROLES, _guard

PALIERS = {"Compte Pro": 500, "Quincaillerie": 300, "Technicien": 200, "Pro Grand Rayon": 200}
DT = "Plafond Client B2B"
EXCLUS = {"Dettes - A&S", "Chèques sans provision - A&S", "Traite Bancaire sans provision - A&S",
          "Chèques - A&S", "Traite Bancaire - A&S", "Livraison Aramex - A&S", "Perte de non paiement - A&S",
          "Avance  impôt société - A&S", "Cartes à encaisser - A&S"}
MODES_EXCLUS = {"Dette non payée", "Retenue a la source vente", "Avoir client", "Perte de paiement"}


def montant_decimal(value):
    try:
        d = Decimal(str(value if value not in (None, "") else 0))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("Montant invalide") from exc
    if not d.is_finite() or d < 0:
        raise ValueError("Le montant doit être un nombre positif ou nul.")
    return d


def arrondir_plafond(montant, palier):
    d, p = montant_decimal(montant), montant_decimal(palier)
    if not p:
        raise ValueError("Palier nul")
    return float((d / p).to_integral_value(rounding=ROUND_CEILING) * p) if d else 0.0


def calculer_ligne(client, enc90, enc180, jours, ventilation=None, manuel=None):
    v, manuel = ventilation or {}, manuel or {}
    e90, e180 = max(Decimal(0), Decimal(str(enc90))), max(Decimal(0), Decimal(str(enc180)))
    m = max(e90 / 3, e180 / 6)
    brut = m * montant_decimal(jours) / 30
    calcule = arrondir_plafond(brut, PALIERS[client["customer_group"]])
    actif = bool(cint(manuel.get("manuel_actif")))
    effectif = float(montant_decimal(manuel.get("plafond_manuel"))) if actif else calcule
    dette, inconnu = flt(v.get("livree"), 3), flt(v.get("a_rapprocher"), 3)
    atteint = dette > 0 and Decimal(str(dette)) >= Decimal(str(effectif))
    depasse = Decimal(str(dette)) > Decimal(str(effectif))
    etat = "depasse" if depasse else "atteint" if atteint else "a_rapprocher" if inconnu > .001 else "comptant" if effectif == 0 else "disponible"
    return {"client": client["name"], "nom": client.get("customer_name") or client["name"], "groupe": client["customer_group"],
            "encaissements_90": flt(e90,3), "encaissements_180": flt(e180,3), "mensuel_90": flt(e90/3,3), "mensuel_180": flt(e180/6,3),
            "base_mensuelle": flt(m,3), "jours_dette": int(jours), "palier": PALIERS[client["customer_group"]],
            "plafond_brut": flt(brut,3), "plafond_calcule": calcule, "manuel_actif": actif,
            "plafond_manuel": flt(manuel.get("plafond_manuel"),3), "plafond_effectif": effectif,
            "source_plafond": "manuel" if actif else "calcul", "manuel_modifie_le": str(manuel.get("modified") or ""),
            "manuel_modifie_par": manuel.get("modified_by"), "remarque": manuel.get("remarque") or "",
            "dette_livree": dette, "dette_livree_non_datee": flt(v.get("livree_non_datee"),3),
            "dette_non_livree": flt(v.get("non_livree"),3), "a_rapprocher": inconnu,
            "solde_comptable": flt(v.get("total"),3), "marge": flt(max(0,effectif-dette),3),
            "taux_utilisation": round(100*dette/effectif,1) if effectif else None, "etat": etat,
            "atteint": atteint, "depasse": depasse, "ristourne_suspendue": atteint,
            "calcul_fiable": inconnu <= .001, "anomalies": list(v.get("anomalies") or []),
            "instruction": "Encaisser un règlement avant une nouvelle livraison à crédit. Ristourne suspendue jusqu'au retour sous le plafond." if atteint else
                           "Solde à rapprocher avant une nouvelle livraison à crédit." if inconnu > .001 else
                           "Paiement avant livraison : plafond nul." if not effectif else ""}


def _encaissements(clients, jour):
    """Cash à réception et banque réelle ; aucun double compte d'un dépôt cash vers banque."""
    accounts = frappe.get_all("Account", filters={"is_group":0,"root_type":"Asset","account_type":["in",["Cash","Bank"]]}, fields=["name","account_type"])
    cash = {a.name for a in accounts if a.account_type == "Cash"} - EXCLUS
    bank = set(frappe.get_all("Bank Account", filters={"is_company_account":1}, pluck="account")) - EXCLUS
    bank.update(a.name for a in accounts if "banque" in a.name.lower() and a.name not in EXCLUS)
    # Certains encaissements cash ont été collectés sur des comptes de personnes :
    # espèces reçues reste du cash ; un chèque sur ces comptes n'est pas une banque.
    intermediates = {a.name for a in accounts} - EXCLUS - cash - bank
    rows = frappe.db.sql("""SELECT name,party,posting_date,payment_type,paid_to,paid_from,mode_of_payment,
                           base_received_amount,base_paid_amount,custom_impaye_origine,reference_no
                           FROM `tabPayment Entry` WHERE docstatus=1 AND posting_date BETWEEN %s AND %s
                           AND ((party_type='Customer' AND party IN %s) OR payment_type='Internal Transfer')""",
                         (add_days(jour,-179),jour,tuple(clients)),as_dict=True)
    origins = {r.custom_impaye_origine or r.reference_no for r in rows if r.payment_type == "Internal Transfer" and (r.custom_impaye_origine or r.reference_no)}
    provenance = {r.name:r for r in frappe.get_all("Payment Entry",filters={"name":["in",list(origins)],"docstatus":1,"party_type":"Customer"},fields=["name","party","paid_to"])} if origins else {}
    out = defaultdict(lambda:[Decimal(0),Decimal(0)])
    for r in rows:
        compte = r.paid_to if r.payment_type != "Pay" else r.paid_from
        reel = compte in cash or compte in bank or (compte in intermediates and r.mode_of_payment == "Espèces")
        if not reel or r.mode_of_payment in MODES_EXCLUS:
            continue
        client = r.party
        if r.payment_type == "Internal Transfer":
            origine = provenance.get(r.custom_impaye_origine or r.reference_no)
            if not origine or r.paid_from not in {"Chèques sans provision - A&S","Traite Bancaire sans provision - A&S"}:
                continue
            client = origine.party
        elif r.payment_type not in ("Receive","Pay"):
            continue
        if client not in clients:
            continue
        valeur = Decimal(str(r.base_paid_amount if r.payment_type == "Pay" else r.base_received_amount)) * (-1 if r.payment_type == "Pay" else 1)
        out[client][1] += valeur
        if getdate(r.posting_date) >= getdate(add_days(jour,-89)):
            out[client][0] += valeur
    return out


def _permissions_plafond():
    autorise = bool(set(frappe.get_roles()) & set(ROLES)) and frappe.db.table_exists(DT)
    return {action: bool(autorise and frappe.has_permission(DT, ptype=action))
            for action in ("read", "create", "write")}


def _peut_modifier_plafond(client, manuel, permissions):
    action = "write" if manuel else "create"
    if not permissions["read"] or not permissions[action]:
        return False
    if not frappe.has_permission("Customer", ptype="read", doc=client):
        return False
    # Les champs du réglage, dont son propriétaire, sont lus en une seule requête.
    # Le lien client permet aussi à Frappe d'appliquer les User Permissions.
    doc = frappe.get_doc(dict(manuel or {"owner": frappe.session.user}, doctype=DT, customer=client))
    return bool(frappe.has_permission(DT, ptype="read", doc=doc)
                and frappe.has_permission(DT, ptype=action, doc=doc))


def _lignes(aujourdhui=None):
    from customization_app.politique_paiement import regles, regle_du_client
    from customization_app.profils_paiement import base_plafond
    from customization_app.api import get_relance_clients
    jour = getdate(aujourdhui or nowdate())
    from customization_app.clients_b2b import _champs_badge_paiement
    clients = frappe.get_all("Customer", filters={"customer_group":["in",GROUPES_B2B]}, fields=["name","customer_name","customer_group","custom_generation_facture_mensuelle", *_champs_badge_paiement()], order_by="customer_name")
    if not clients:
        return []
    from customization_app.badges_client import retours_aramex_des_clients
    retours_aramex = retours_aramex_des_clients([c.name for c in clients])
    enc = _encaissements({c.name for c in clients},jour)
    relance = get_relance_clients()["clients"]
    if any("dette_livree" not in c for c in relance):
        frappe.throw("Le calcul de la dette livrée est indisponible. Réessayer avant d'utiliser la ristourne.")
    dettes = {c["customer"]:c["dette_livree"] for c in relance}
    manuels = {m.customer:m for m in frappe.get_all(DT,fields=["name","owner","customer","manuel_actif","plafond_manuel","modified","modified_by","remarque"])} if frappe.db.table_exists(DT) else {}
    r = regles()
    from customization_app.profils_paiement import presentation_condition
    from customization_app.relance_responsable import peut_affecter
    from customization_app.reglages_clients_b2b import lecture_clients

    lignes = []
    autorise = peut_affecter()
    permissions = _permissions_plafond()
    reglages = lecture_clients([c.name for c in clients])
    for c in clients:
        regle = regle_du_client(r, c.name, c.customer_group, jour)
        ligne = calculer_ligne(c, *enc[c.name], base_plafond(regle), dettes.get(c.name), manuels.get(c.name))
        ligne.update(presentation_condition(regle), peut_modifier_accord=autorise,
                     peut_modifier_plafond=_peut_modifier_plafond(c.name, manuels.get(c.name), permissions),
                     retour_aramex=retours_aramex.get(c.name),
                     badge_paiement=c.get("custom_badge_paiement"), detail_badge=c.get("custom_badge_paiement_detail"))
        ligne.update(reglages.get(c.name, {}))
        lignes.append(ligne)
    return lignes


def etat_client(client, aujourdhui=None, actualiser=False):
    groupe = frappe.db.get_value("Customer",client,"customer_group")
    if groupe not in PALIERS:
        return None
    # Cache de cette requête uniquement ; un nouvel encaissement est visible à la requête suivante.
    key = "_plafonds_b2b_" + str(aujourdhui or nowdate())
    if actualiser:
        frappe.flags.pop(key, None)
        frappe.flags.pop("_prime_dettes", None)
        frappe.flags.pop("_prime_dettes_pieces", None)
    if key not in frappe.flags:
        frappe.flags[key] = {l["client"]:l for l in _lignes(aujourdhui)}
    return frappe.flags[key].get(client)


@frappe.whitelist()
def tableau():
    _guard()
    frappe.has_permission(DT, ptype="read", throw=True)
    from customization_app.badges_client import PAIEMENTS, RETOUR_ARAMEX, legende
    lignes = _lignes()
    return {"date":nowdate(),"groupes":list(PALIERS),"badges":(*PAIEMENTS, RETOUR_ARAMEX),"guide_badges":legende()[0],
        "permissions_plafond":_permissions_plafond(),"lignes":lignes,"kpi":{
        "clients":len(lignes),"atteints":sum(l["atteint"] for l in lignes),"manuels":sum(l["manuel_actif"] for l in lignes),
        "dette_livree":flt(sum(l["dette_livree"] for l in lignes),3)}}


def _valeurs_manuelles(actif, montant, remarque):
    if str(actif) not in ("0","1","True","False"):
        frappe.throw("Choisissez le mode manuel ou automatique.")
    active = str(actif) in ("1","True")
    try:
        val = float(montant_decimal(montant).quantize(Decimal('.001'),rounding=ROUND_HALF_UP))
    except (ValueError, InvalidOperation, OverflowError) as exc:
        frappe.throw(str(exc) if isinstance(exc, ValueError) else "Montant invalide.")
    if active and montant in (None,""):
        frappe.throw("Saisissez le montant manuel, y compris zéro si souhaité.")
    if remarque is not None and not isinstance(remarque, str):
        frappe.throw("Le motif du réglage doit être un texte.")
    return int(active), val, remarque.strip() if remarque is not None else None


def _selection_manuelle(clients, versions):
    try:
        clients = json.loads(clients) if isinstance(clients, str) else clients
        versions = json.loads(versions) if isinstance(versions, str) else versions
    except (ValueError, TypeError):
        frappe.throw("La sélection des clients ou les versions sont invalides.")
    if (not isinstance(clients, list) or not clients
            or any(not isinstance(client, str) or not client.strip() for client in clients)):
        frappe.throw("Sélectionnez au moins un client.")
    if len(set(clients)) != len(clients):
        frappe.throw("Un client ne peut figurer qu'une fois dans la sélection.")
    if (not isinstance(versions, dict) or set(versions) != set(clients)
            or any(not isinstance(version, str) for version in versions.values())):
        frappe.throw("Les versions de tous les plafonds sélectionnés sont requises. Rafraîchissez le tableau.")
    return clients, versions


def _vider_cache_plafonds():
    for key in list(frappe.flags):
        if key.startswith("_plafonds_b2b_"):
            frappe.flags.pop(key,None)


@frappe.whitelist(methods=["POST"])
def enregistrer_manuels(clients, actif, montant=None, versions=None, remarque=None):
    """Même réglage explicite pour tout le lot, ou aucune modification."""
    _guard()
    frappe.has_permission(DT, ptype="read", throw=True)
    clients, versions = _selection_manuelle(clients, versions)
    active, val, note = _valeurs_manuelles(actif, montant, remarque)
    point = "plafonds_b2b_" + frappe.generate_hash(length=10)
    frappe.db.savepoint(point)
    try:
        documents = []
        for client in sorted(clients):
            # Ordre stable et verrou Customer : la première création du réglage
            # doit être sérialisée aussi, même si sa ligne n'existe pas encore.
            frappe.db.sql("SELECT name FROM tabCustomer WHERE name=%s FOR UPDATE", (client,))
            customer = frappe.get_doc("Customer", client, for_update=True)
            customer.check_permission("read")
            if customer.customer_group not in PALIERS:
                frappe.throw("Ce client n'appartient pas aux groupes B2B concernés : " + client)
            exists = frappe.db.exists(DT, client)
            doc = frappe.get_doc(DT, client, for_update=True) if exists else frappe.new_doc(DT)
            doc.customer = client
            doc.check_permission("read")
            doc.check_permission("write" if exists else "create")
            if (str(doc.modified) if exists else "") != versions[client]:
                frappe.throw("Le plafond a changé depuis votre lecture : " + client
                             + ". Rafraîchissez avant d'enregistrer.", frappe.TimestampMismatchError)
            documents.append(doc)
        # Tous les droits, groupes et versions sont validés avant le premier save.
        for doc in documents:
            doc.manuel_actif, doc.plafond_manuel = active, val
            if note is not None:
                doc.remarque = note
            doc.save()
        _vider_cache_plafonds()
        par_client = {ligne["client"]: ligne for ligne in _lignes()}
        return {"lignes": [par_client[client] for client in clients], "modifies": len(documents)}
    except Exception:
        frappe.db.rollback(save_point=point)
        _vider_cache_plafonds()
        for client in clients:
            frappe.clear_document_cache(DT, client)
        raise


@frappe.whitelist(methods=["POST"])
def enregistrer_manuel(client, actif, montant=None, modifie_le=None, remarque=None):
    """Compatibilité de l'API unitaire ; mêmes contrôles et même transaction."""
    return enregistrer_manuels([client], actif, montant, {client: modifie_le or ""}, remarque)["lignes"][0]
