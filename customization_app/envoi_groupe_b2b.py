"""SMS et e-mails groupés depuis « Activité clients » (/app/clients-b2b), sur les clients cochés.

Demande du propriétaire (11/12/2026) : « ajoute une manière pour envoyer des SMS groupés / e-mail si l'e-mail existe ».

Aucun nouveau chemin d'envoi :

- SMS : on PRÉPARE une « Compagne SMS » en brouillon avec les clients cochés et le message. Rien ne part : la
  campagne s'ouvre, on relit la liste, et c'est son bouton « Envoyer SMS » qui envoie (avec ses garde-fous, dont la
  simulation sur le dev, `compagne_sms.simulation_dev`).
- E-mail : `bons_email.envoyer` (file d'envoi de Frappe, lien de désinscription, simulation sur le dev), un e-mail
  par client qui a une adresse valable, après confirmation à l'écran.

Sont écartés, et comptés dans l'aperçu : fiche désactivée, client qui a dit « Non » aux messages
(`Customer.custom_envoi_sms`, `relances_config.clients_refus_sms`), pas de mobile tunisien valable (SMS), pas
d'adresse valable (e-mail), et pour le SMS les clients sans « accès fiche client » — la campagne SMS les ignore.

Réservé à qui peut créer une campagne SMS (Responsable des ventes, direction) parmi les rôles de la page.
`repartir`, `texte_pour` et `page_email` sont PURES (tests sans base).
"""
import re

import frappe
from frappe import _
from frappe.utils import cint

MAX_CLIENTS = 500
MAX_MESSAGE = 1000
VARIABLE_NOM = re.compile(r"\{\{\s*nom_client\s*\}\}")
MOTIFS_SMS = ("inactif", "refus", "sans_acces_fiche", "sans_mobile")
MOTIFS_EMAIL = ("inactif", "refus", "sans_email")
LIBELLES = {
    "inactif": "fiche désactivée",
    "refus": "ont dit « Non » aux messages",
    "sans_acces_fiche": "sans accès à la fiche client (la campagne SMS les ignore)",
    "sans_mobile": "sans numéro de mobile valable",
    "sans_email": "sans adresse e-mail valable",
}


# ── Règles pures ─────────────────────────────────────────────────────────────

def repartir(fiches: list) -> dict:
    """Qui reçoit quoi. `fiches` : [{"client", "nom", "numeros": [...], "email", "autorise", "refus", "inactif"}].
    Rend {"sms": {"retenus": [fiches], "ecartes": {motif: [noms]}}, "email": {…}}. PURE."""
    out = {"sms": {"retenus": [], "ecartes": {m: [] for m in MOTIFS_SMS}},
           "email": {"retenus": [], "ecartes": {m: [] for m in MOTIFS_EMAIL}}}
    for f in fiches:
        nom = f.get("nom") or f.get("client")
        commun = "inactif" if f.get("inactif") else "refus" if f.get("refus") else None
        motif = commun or ("sans_acces_fiche" if not f.get("autorise", True) else None) or (
            None if f.get("numeros") else "sans_mobile")
        (out["sms"]["ecartes"][motif].append(nom) if motif else out["sms"]["retenus"].append(f))
        motif = commun or (None if f.get("email") else "sans_email")
        (out["email"]["ecartes"][motif].append(nom) if motif else out["email"]["retenus"].append(f))
    return out


def texte_pour(message: str, nom_client: str) -> str:
    """Le message d'un client : « {{ nom_client }} » remplacé par son nom. PURE."""
    return VARIABLE_NOM.sub(lambda _m: nom_client or "", message or "").strip()


def page_email(message: str, nom_client: str, signature: str = "", numeros: str = "") -> str:
    """Le corps HTML d'un e-mail : le texte saisi, échappé, un paragraphe par ligne vide, puis la signature. PURE."""
    echappe = frappe.utils.escape_html(texte_pour(message, nom_client))
    paragraphes = [p.strip().replace("\n", "<br>") for p in re.split(r"\n\s*\n", echappe) if p.strip()]
    pied = " · ".join(x for x in (frappe.utils.escape_html(signature or ""), frappe.utils.escape_html(numeros or "")) if x)
    return ('<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.5;color:#1f2937;">%s%s</div>'
            % ("".join("<p>%s</p>" % p for p in paragraphes),
               '<p style="color:#6b7280;font-size:12px;border-top:1px solid #e5e7eb;padding-top:8px;">%s</p>' % pied
               if pied else ""))


def _verifier_message(message, sujet=None, avec_sujet=False) -> str:
    message = (message or "").strip() if isinstance(message, str) else ""
    if not message:
        frappe.throw(_("Écrivez le message."))
    if len(message) > MAX_MESSAGE:
        frappe.throw(_("Message trop long : {0} caractères au plus.").format(MAX_MESSAGE))
    if avec_sujet and not (isinstance(sujet, str) and sujet.strip()):
        frappe.throw(_("Écrivez l'objet de l'e-mail."))
    return message


# ── Droits et lecture ────────────────────────────────────────────────────────

def peut() -> bool:
    from customization_app import clients_b2b

    return bool(set(frappe.get_roles()) & set(clients_b2b.ROLES)) and bool(
        frappe.has_permission("Compagne SMS", "create"))


def _exiger():
    if not peut():
        frappe.throw(_("Réservé à qui peut créer une campagne SMS."), frappe.PermissionError)


def _noms(clients) -> list:
    if isinstance(clients, str):
        clients = frappe.parse_json(clients)
    noms = list(dict.fromkeys(c.strip() for c in (clients or []) if isinstance(c, str) and c.strip()))
    if not noms:
        frappe.throw(_("Cochez au moins un client."))
    if len(noms) > MAX_CLIENTS:
        frappe.throw(_("Au plus {0} clients à la fois.").format(MAX_CLIENTS))
    return noms


def _fiches(noms: list) -> list:
    from customization_app import bons_email, clients_b2b
    from customization_app import relances_config as RC
    from customization_app.customize_erpnext.doctype.compagne_sms import compagne_sms as CS

    champs = ["name", "customer_name", "customer_group", "custom_liste_telephone", "email_id", "disabled"]
    champs += [f for f in CS.AUTORISATION_FIELDS if frappe.db.has_column("Customer", f)]
    lus = {f.name: f for f in frappe.get_all(
        "Customer", filters={"name": ["in", noms], "customer_group": ["in", clients_b2b.GROUPES_B2B]},
        fields=champs, limit_page_length=0)}
    inconnus = [n for n in noms if n not in lus]
    if inconnus:
        frappe.throw(_("Pas un client de cette page : {0}").format(", ".join(inconnus[:5])))
    refus = RC.clients_refus_sms()
    out = []
    for n in noms:
        f = lus[n]
        # Les numéros viennent de la seule « liste de téléphones » de la fiche : la ligne de campagne la relit
        # elle-même (fetch_from `client.custom_liste_telephone`), un numéro pris ailleurs n'y arriverait pas.
        brut = f.get("custom_liste_telephone") or ""
        out.append({"client": n, "nom": f.customer_name or n, "groupe": f.customer_group or "", "telephones": brut,
                    "numeros": CS.traiter_numero_tel(brut) or [], "email": bons_email.premiere_adresse(f.get("email_id")),
                    "autorise": CS.is_customer_authorized_from_dict(f), "refus": n in refus, "inactif": bool(cint(f.disabled))})
    return out


def _resume(partie: dict) -> dict:
    return {"retenus": len(partie["retenus"]),
            "ecartes": [{"motif": m, "libelle": LIBELLES[m], "nombre": len(noms), "noms": noms[:12]}
                        for m, noms in partie["ecartes"].items() if noms]}


# ── Appels de la page ────────────────────────────────────────────────────────

@frappe.whitelist()
def contexte() -> dict:
    """Pour la page : montrer ou non le bouton « SMS / e-mail », et dire si les envois sont simulés (dev)."""
    from customization_app import bons_email

    return {"peut": peut(), "simulation": bool(bons_email.simulation()), "max_clients": MAX_CLIENTS,
            "max_message": MAX_MESSAGE}


@frappe.whitelist(methods=["POST"])
def apercu(clients) -> dict:
    """Combien de clients cochés recevront un SMS, un e-mail, et qui est écarté. Lecture seule."""
    _exiger()
    r = repartir(_fiches(_noms(clients)))
    return {"sms": _resume(r["sms"]), "email": _resume(r["email"])}


@frappe.whitelist(methods=["POST"])
def campagne_sms(clients, message, titre=None) -> dict:
    """Prépare une « Compagne SMS » en BROUILLON avec les clients cochés. Aucun SMS ne part d'ici."""
    _exiger()
    message = _verifier_message(message)
    r = repartir(_fiches(_noms(clients)))["sms"]
    if not r["retenus"]:
        frappe.throw(_("Aucun des clients cochés ne peut recevoir de SMS."))
    doc = frappe.new_doc("Compagne SMS")
    doc.titre = (titre or "").strip()[:140] or "Activité clients — %s" % frappe.utils.format_datetime(
        frappe.utils.now_datetime(), "dd/MM/yyyy HH:mm")
    doc.message = message
    for f in r["retenus"]:
        doc.append("liste_des_clients", {"client": f["client"], "nom_client": f["nom"], "group_client": f["groupe"],
                                         "liste_tel": f.get("telephones") or ", ".join(f["numeros"]), "envoyer": 1})
    doc.insert()
    return dict(_resume(r), campagne=doc.name)


@frappe.whitelist(methods=["POST"])
def emails(clients, sujet, message) -> dict:
    """Un e-mail par client coché qui a une adresse valable. Sur le dev, `bons_email` simule : rien ne part."""
    from customization_app import bons_email

    _exiger()
    message = _verifier_message(message, sujet, avec_sujet=True)
    sujet = sujet.strip()[:140]
    r = repartir(_fiches(_noms(clients)))["email"]
    if not r["retenus"]:
        frappe.throw(_("Aucun des clients cochés n'a d'adresse e-mail valable."))
    signature, numeros = bons_email._coordonnees()
    simulation = bool(bons_email.simulation())
    partis, echecs = 0, []
    for f in r["retenus"]:
        envoi = bons_email.envoyer(f["client"], sujet, page_email(message, f["nom"], signature, numeros))
        if not bons_email.parti(envoi):
            echecs.append(f["nom"])
            continue
        partis += 1
        if not simulation:
            # Un commentaire (pas « Info » : l'historique client ne lit pas les « Info ») pour retrouver l'envoi.
            frappe.get_doc({"doctype": "Comment", "comment_type": "Comment", "reference_doctype": "Customer",
                            "reference_name": f["client"],
                            "content": "✉️ E-mail groupé « %s » envoyé à %s (Activité clients)." % (
                                frappe.utils.escape_html(sujet), frappe.utils.escape_html(envoi.get("adresse") or ""))}
                           ).insert(ignore_permissions=True)
    return dict(_resume(r), partis=partis, echecs=echecs[:12], simulation=simulation)
