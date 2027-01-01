"""Facture demandée par le client après un entretien ou une réparation (11/12/2026).

SA DÉCISION (Wassim Koubaa, 11/12/2026) : les commandes qu'un technicien crée après un ENTRETIEN ou une RÉPARATION
restent en dette quand le client « paie sur facture » — et la facture venait tard (jusqu'à 56 jours), ou jamais.
1. À la clôture de la tâche, le technicien dit si le client demande une facture (`demander`).
2. Le lendemain, pour un client qui a un MATRICULE FISCAL, la facture est créée et validée toute seule (même geste que
   « Créer → Facture » sur la commande), puis envoyée par e-mail (`passage`, tous les matins).
3. Pas d'e-mail : un SMS demande au client de le donner (page publique /facture-email), la facture part dès qu'il l'a fait.
4. Pas de matricule fiscal : rien ne part ; la ligne attend chez Salma avec ce qu'il y a à faire.
5. Le suivi des dettes montre, par client, les factures demandées et leur état (`par_client`).

PÉRIMÈTRE (sa précision du 11/12/2026) : seulement les clients HORS B2B. Un client des groupes pros (Technicien,
Quincaillerie, Compte Pro, Pro Grand Rayon) garde ses règles à lui : la question ne lui est pas posée, rien ne part.

CLÔTURE AVEC UNE DETTE (sa décision du 11/12/2026, plus tard) : quand le client n'a pas tout payé, la question est
obligatoire ; sur « Oui », le technicien note SUR PLACE le matricule fiscal ou le CIN (une seule case, `identite`) et
l'e-mail si la fiche n'en a pas. Ce qu'il note est écrit sur la fiche du client quand elle est vide (jamais par-dessus).
Sans dette, rien n'est obligatoire. Un client sans e-mail : la case « pas d'e-mail » (`sans_email`), le bureau remet
la facture autrement (« Facture remise »).

QUI SE VOIT POSER LA QUESTION (sa décision du 11/12/2026, après-midi) : seulement les clients qui ont un profil de paiement
posé dans le paramétrage (Config Prime, accords par client — `profil_du_client`). Les autres paient comptant : le
technicien ne leur propose pas de facture. La reprise des dettes déjà là, elle, ne regarde pas le profil.

Une ligne « Facture Demandee » par commande porte tout l'état. ⚠️ `Customer.tax_id` contient souvent un CIN
(« CIN : 0049… ») : ce n'est pas un matricule fiscal (`est_matricule`).

⛔ DEV : la base de dev porte les vraies adresses et les vrais numéros. Rien ne part en developer_mode (même garde que
les SMS et les e-mails des bons) ; la facture, elle, est bien créée.

`est_matricule`, `identite`, `canal`, `texte_sms`, `contenu_email`, `a_faire` sont PURES.
"""
from __future__ import annotations

import re
import secrets

import frappe
from frappe.rate_limiter import rate_limit
from frappe.utils import cint, escape_html, flt, formatdate, get_datetime, getdate, now_datetime, nowdate

DOCTYPE = "Facture Demandee"
TACHE = "Tache de travail"
TYPES = ("Entretien", "Réparation")

A_FACTURER = "À facturer"
ENVOYEE = "Facture envoyée"
SMS_ENVOYE = "E-mail demandé par SMS"
SANS_MATRICULE = "Matricule fiscal manquant"
SANS_COORDONNEES = "Coordonnées manquantes"
SANS_FACTURE = "Sans facture"
ECHEC = "Échec"
OUVERTS = (A_FACTURER, SMS_ENVOYE, SANS_MATRICULE, SANS_COORDONNEES, ECHEC)

O_TECHNICIEN, O_REPRISE, O_BUREAU = "Technicien", "Reprise des dettes", "Bureau"

MAX_PAR_PASSAGE = 40          # un passage ne crée jamais plus de factures que cela
ECHECS_DE_SUITE = 3           # au-delà, le passage s'arrête (une panne ne doit pas se répéter 40 fois)
ROLES_SUIVI = ("System Manager", "Sales Manager", "Accounts Manager", "Accounts User")
ALPHABET_JETON = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
LONGUEUR_JETON = 10
PAGE_EMAIL = "/facture-email"


def log(msg):
    frappe.logger("facture_demandee").info(msg)


# ── Fonctions pures ──────────────────────────────────────────────────────────

_MATRICULE = re.compile(r"^\d{4,9}\s*[/ .\-]*\s*[A-Za-z]")
_CIN = re.compile(r"^c\W*i\W*n?\b", re.I)


def est_matricule(valeur) -> bool:
    """Un matricule fiscal tunisien : des chiffres suivis de la lettre-clé (« 1547742 / B/M/A/000 », « 1922751W »).
    Un CIN (« CIN : 00499691 », « C I N° 0838… », huit chiffres seuls) n'en est pas un. PURE."""
    v = " ".join(str(valeur or "").split())
    if not v or "cin" in v.lower() or _CIN.match(v):
        return False
    return bool(_MATRICULE.match(v))


_CIN_SAISI = re.compile(r"^(?:c\W*i\W*n?\W*(?:n\W*)?)?(\d{8})$", re.I)


def identite(valeur) -> tuple[str, str]:
    """Ce que le technicien tape dans la case unique « Matricule fiscal ou CIN » : ('matricule', la valeur),
    ('cin', 'CIN : 01234567') ou ('', '') quand ce n'est ni l'un ni l'autre. PURE."""
    v = " ".join(str(valeur or "").split())
    if est_matricule(v):
        return "matricule", v[:60]
    m = _CIN_SAISI.match(v)
    if m:
        return "cin", "CIN : %s" % m.group(1)
    return "", ""


def canal(matricule: bool, email: str | None, mobile: str | None, sms_deja: bool = False) -> str:
    """Ce que le passage fait d'une facture prête : 'matricule' (bloquée), 'email', 'sms', 'attente_email' (SMS déjà
    parti, on attend l'adresse) ou 'rien' (ni e-mail ni mobile). PURE."""
    if not matricule:
        return "matricule"
    if email:
        return "email"
    if mobile:
        return "attente_email" if sms_deja else "sms"
    return "rien"


def texte_sms(lien: str, signature: str = "Aqua World") -> str:
    """Le SMS qui demande l'e-mail. Court : un seul SMS avec le lien. PURE."""
    return "%s : votre facture est prete. Pour la recevoir par e-mail, donnez votre adresse ici : %s" % (signature, lien)


def contenu_email(nom_client: str, numero: str, jour, total: float, reste: float = 0.0, quoi: str = "",
                  telephones: str = "", signature: str = "") -> tuple[str, str]:
    """(sujet, page) de l'e-mail qui porte la facture en pièce jointe. PURE."""
    from customization_app.bons_email import _page

    nom = " ".join(str(nom_client or "").split())
    montant = lambda v: ("%.3f" % flt(v)).replace(".", ",") + " DT"  # noqa: E731
    lignes = ["Bonjour %s," % escape_html(nom),
              "Veuillez trouver ci-joint votre facture n° <b>%s</b> du %s, d’un montant de <b>%s</b>%s." % (
                  escape_html(str(numero or "")), escape_html(formatdate(jour, "dd/MM/yyyy")), montant(total),
                  (" (%s)" % escape_html(quoi)) if quoi else "")]
    if flt(reste) > 0.009:
        lignes.append("Reste à régler : <b>%s</b>. Pour un virement, notre RIB figure sur la facture." % montant(reste))
    else:
        lignes.append("Cette facture est réglée. Merci.")
    lignes.append("Merci de votre confiance.")
    return ("Votre facture Aqua World n° %s" % (numero or ""),
            _page("Votre facture", lignes, "", "", signature, telephones))


def a_faire(etat: str, precision: str = "") -> str:
    """La phrase « À faire » lue par Salma. PURE."""
    phrases = {
        A_FACTURER: "Rien : la facture part au prochain passage du matin.",
        ENVOYEE: "",
        SMS_ENVOYE: "Le client doit donner son e-mail (SMS envoyé). Sans réponse : l’appeler, saisir l’e-mail sur sa fiche, puis « Renvoyer ».",
        SANS_MATRICULE: "Demander le matricule fiscal au client, le saisir sur sa fiche, puis « Renvoyer ». Particulier : « Pas de facture ».",
        SANS_COORDONNEES: "Pas d’e-mail pour envoyer la facture : la remettre au client autrement puis « Facture remise », ou saisir son e-mail sur sa fiche puis « Renvoyer ».",
        SANS_FACTURE: "",
        ECHEC: "À regarder, puis « Renvoyer ».",
    }
    base = phrases.get(etat, "")
    return (base + (" " if base and precision else "") + (precision or "")).strip()


# ── Lectures ─────────────────────────────────────────────────────────────────

def simulation() -> bool:
    from customization_app import bons_email

    return bons_email.simulation()


def hors_b2b(client: str | None) -> bool:
    """Vrai pour un client hors des groupes pros : le seul périmètre de la facture demandée."""
    from customization_app.clients_b2b import GROUPES_B2B

    return bool(client) and frappe.db.get_value("Customer", client, "customer_group") not in GROUPES_B2B


def profil_du_client(client: str) -> str | None:
    """Le profil de paiement posé SUR LE CLIENT dans le paramétrage (Config Prime, accord en cours). None : le client n'y
    est pas — il paie comptant à la livraison, et le technicien ne lui propose pas de facture."""
    if not client:
        return None
    for l in frappe.get_all("Config Prime Accord Paiement", filters={"parenttype": "Config Prime", "customer": client},
                            fields=["profil_paiement", "valable_jusqu_au"]):
        if l.profil_paiement and l.profil_paiement != "comptant" and (
                not l.valable_jusqu_au or getdate(l.valable_jusqu_au) >= getdate(nowdate())):
            return l.profil_paiement
    return None


def _tache(commande: str) -> dict | None:
    """La tâche d'entretien ou de réparation qui porte cette commande, sinon None."""
    rows = frappe.get_all(TACHE, filters={"commande_client": commande, "custom_type_dintervention": ["in", TYPES]},
                          fields=["name", "custom_type_dintervention"], limit=1)
    return rows[0] if rows else None


def coordonnees(client: str, email_note: str | None = None) -> tuple[str | None, str | None]:
    """(e-mail, mobile) du client : sa fiche, puis l'adresse notée par le technicien ou confirmée par lui, puis ses contacts."""
    from customization_app import bons_email
    from customization_app.customize_erpnext.doctype.compagne_sms.compagne_sms import traiter_numero_tel

    email = bons_email.adresse(client) or bons_email.premiere_adresse(email_note)
    fiche = frappe.db.get_value("Customer", client, ["custom_liste_telephone", "mobile_no"], as_dict=True) or {}
    mobiles = traiter_numero_tel(fiche.get("custom_liste_telephone") or "") or traiter_numero_tel(fiche.get("mobile_no") or "")
    if not email or not mobiles:
        contacts = frappe.get_all("Dynamic Link", filters={"parenttype": "Contact", "link_doctype": "Customer", "link_name": client},
                                  pluck="parent")
        if contacts and not email:
            for adresse in frappe.get_all("Contact Email", filters={"parent": ["in", contacts]}, pluck="email_id",
                                          order_by="is_primary desc, idx asc"):
                email = bons_email.premiere_adresse(adresse)
                if email:
                    break
        if contacts and not mobiles:
            for tel in frappe.get_all("Contact Phone", filters={"parent": ["in", contacts]}, pluck="phone",
                                      order_by="is_primary_mobile_no desc, idx asc"):
                mobiles = traiter_numero_tel(tel or "")
                if mobiles:
                    break
    return email, (mobiles[0] if mobiles else None)


def reste_du(commande: str) -> float:
    """Ce que la commande doit encore, selon le suivi des dettes (« Relance paiements »)."""
    from customization_app import rapport_prime

    return flt((rapport_prime._dettes_ouvertes().get(commande) or {}).get("montant"))


def facture_de(commande: str) -> tuple[str | None, str | None]:
    """(facture validée, brouillon) déjà liés à la commande par leurs lignes."""
    rows = frappe.db.sql("""
        SELECT si.name, si.docstatus FROM `tabSales Invoice` si
        JOIN `tabSales Invoice Item` i ON i.parent = si.name
        WHERE i.sales_order = %s AND si.docstatus < 2 AND IFNULL(si.is_return, 0) = 0
        GROUP BY si.name, si.docstatus ORDER BY si.docstatus DESC, si.posting_date DESC, si.creation DESC""", commande)
    validee = next((r[0] for r in rows if r[1] == 1), None)
    brouillon = next((r[0] for r in rows if r[1] == 0), None)
    return validee, brouillon


def facture_a_la_main(client: str, total: float, depuis) -> str | None:
    """Une facture validée du même client, du même montant, faite depuis la commande, dont AUCUNE ligne ne cite une
    commande : très probablement la facture de cette vente saisie à la main. On ne facture pas une seconde fois."""
    rows = frappe.db.sql("""
        SELECT si.name FROM `tabSales Invoice` si
        WHERE si.customer = %s AND si.docstatus = 1 AND IFNULL(si.is_return, 0) = 0 AND si.posting_date >= %s
          AND ABS(si.grand_total - %s) < 0.01
          AND NOT EXISTS (SELECT 1 FROM `tabSales Invoice Item` i WHERE i.parent = si.name AND IFNULL(i.sales_order, '') != '')
        ORDER BY si.posting_date LIMIT 1""", (client, getdate(depuis), flt(total)))
    return rows[0][0] if rows else None


def _bl_brouillon(commande: str) -> str | None:
    rows = frappe.db.sql("""
        SELECT DISTINCT dn.name FROM `tabDelivery Note` dn JOIN `tabDelivery Note Item` i ON i.parent = dn.name
        WHERE i.against_sales_order = %s AND dn.docstatus = 0 LIMIT 1""", commande)
    return rows[0][0] if rows else None


def _nouveau_jeton() -> str:
    for _essai in range(50):
        jeton = "".join(secrets.choice(ALPHABET_JETON) for _i in range(LONGUEUR_JETON))
        if not frappe.db.exists(DOCTYPE, {"jeton": jeton}):
            return jeton
    raise RuntimeError("Aucun code de lien libre après 50 essais.")


def _lien(jeton: str) -> str:
    from customization_app.frais_livraison import url_publique

    return url_publique("%s?c=%s" % (PAGE_EMAIL, jeton))


# ── La demande (clôture de tâche, reprise) ───────────────────────────────────

def _ligne(commande: str):
    return frappe.get_doc(DOCTYPE, commande) if frappe.db.exists(DOCTYPE, commande) else None


def inscrire(commande: str, origine: str, par: str | None = None, tache: str | None = None, email: str | None = None,
             matricule: str | None = None, sans_email=None):
    """Crée (ou reprend) la ligne de suivi d'une commande. Ne refait rien pour une facture déjà envoyée."""
    from customization_app import bons_email

    so = frappe.db.get_value("Sales Order", commande, ["customer", "customer_name", "grand_total", "docstatus"], as_dict=True)
    if not so or so.docstatus == 2:
        frappe.throw("Commande introuvable ou annulée.")
    doc = _ligne(commande)
    if doc and doc.etat in (ENVOYEE,):
        return doc
    nouveau = doc is None
    if nouveau:
        doc = frappe.new_doc(DOCTYPE)
        doc.update({"commande": commande, "client": so.customer, "nom_client": so.customer_name, "montant": so.grand_total,
                    "origine": origine, "demandee_par": par or frappe.utils.get_fullname(frappe.session.user),
                    "demandee_le": now_datetime(), "tache": tache or (_tache(commande) or {}).get("name")})
    if doc.etat in (SANS_FACTURE, None, ""):
        doc.etat = A_FACTURER
    if email and bons_email.premiere_adresse(email):
        doc.email_note, doc.sans_email = bons_email.premiere_adresse(email), 0
    elif sans_email is not None:
        doc.sans_email = cint(sans_email)
    if matricule and str(matricule).strip():
        doc.matricule_note = " ".join(str(matricule).split())[:60]
    doc.a_faire = a_faire(doc.etat)
    doc.flags.ignore_permissions = True
    doc.insert() if nouveau else doc.save()
    return doc


def _resume_pour_technicien(commande: str, doc=None) -> dict:
    """Ce que le technicien lit sous sa réponse : ce qui va se passer, et ce qu'il peut demander au client sur place."""
    client = frappe.db.get_value("Sales Order", commande, "customer")
    fiche = " ".join(str(frappe.db.get_value("Customer", client, "tax_id") or "").split())
    matricule = est_matricule(fiche)
    email, mobile = coordonnees(client, doc.email_note if doc else None)
    return {"demandee": bool(doc and doc.etat != SANS_FACTURE), "repondu": bool(doc), "etat": doc.etat if doc else None,
            "matricule": matricule, "identite": bool(fiche), "email": bool(email), "mobile": bool(mobile),
            "sans_email": bool(doc and cint(doc.sans_email)),
            "matricule_note": (doc.matricule_note if doc else "") or "", "email_note": (doc.email_note if doc else "") or ""}


def _commande_de_la_tache(tache: str, commande: str | None = None) -> str | None:
    """La commande d'un entretien ou d'une réparation. Celle de la tâche ; à défaut celle que le dialogue vient de
    choisir (elle n'est posée sur la tâche qu'à la clôture), si elle est bien au client de la tâche."""
    frappe.has_permission(TACHE, "read", doc=tache, throw=True)
    t = frappe.db.get_value(TACHE, tache, ["commande_client", "custom_type_dintervention", "custom_client"], as_dict=True) or {}
    if t.get("custom_type_dintervention") not in TYPES:
        return None
    retenue = t.get("commande_client")
    if not retenue and commande:
        so = frappe.db.get_value("Sales Order", commande, ["customer", "docstatus"], as_dict=True)
        if so and so.docstatus != 2 and t.get("custom_client") and so.customer == t.get("custom_client"):
            retenue = commande
    if not retenue:
        return None
    so = frappe.db.get_value("Sales Order", retenue, ["customer", "docstatus"], as_dict=True)
    if not so or so.docstatus == 2 or not hors_b2b(so.customer):
        return None
    from customization_app.badges_client import clients_de_passage

    if so.customer in clients_de_passage():        # PASSAGER n'est pas un client : pas de fiche à compléter ni à facturer
        return None
    if not profil_du_client(so.customer):           # hors du paramétrage des profils : comptant, pas de facture proposée
        return None
    return retenue


def _noter_sur_la_fiche(client: str, valeur: str, email: str | None, tache: str) -> None:
    """Ce que le technicien a obtenu sur place va sur la fiche du client QUAND ELLE EST VIDE — jamais par-dessus une
    valeur : un matricule tapé alors que la fiche porte déjà autre chose reste sur la ligne, le bureau tranche."""
    from customization_app import bons_email

    ecrit = []
    if valeur and not (frappe.db.get_value("Customer", client, "tax_id") or "").strip():
        frappe.db.set_value("Customer", client, "tax_id", valeur)
        ecrit.append(valeur)
    adresse = bons_email.premiere_adresse(email) if email else None
    if adresse and not (frappe.db.get_value("Customer", client, "email_id") or "").strip():
        frappe.db.set_value("Customer", client, "email_id", adresse, update_modified=False)
        ecrit.append(adresse)
    if ecrit:
        frappe.get_doc("Customer", client).add_comment("Comment", "🧾 Noté par %s à la clôture de %s (facture demandée) : %s." % (
            escape_html(frappe.utils.get_fullname(frappe.session.user)), escape_html(tache), escape_html(" ; ".join(ecrit))))


@frappe.whitelist()
def etat_tache(tache, commande=None):
    """Pour le dialogue de clôture : la question se pose-t-elle, et qu'a-t-on déjà répondu ?"""
    commande = _commande_de_la_tache(tache, commande)
    if not commande:
        return {"applicable": False}
    return dict(_resume_pour_technicien(commande, _ligne(commande)), applicable=True, commande=commande)


@frappe.whitelist(methods=["POST"])
def demander(tache, demandee=1, email=None, matricule=None, commande=None, dette=0, sans_email=None):
    """La réponse du technicien à « Le client demande une facture ? ». Oui : la ligne de suivi est créée (ou
    complétée). Non : une demande pas encore traitée est retirée ; si le client doit encore de l'argent (`dette`),
    le « non » est gardé (ligne « Sans facture ») pour ne pas reposer la question et pour que le suivi le sache."""
    commande = _commande_de_la_tache(tache, commande)
    if not commande:
        frappe.throw("La facture se demande sur un entretien ou une réparation qui a une commande.")
    if email and not frappe.utils.validate_email_address(str(email).strip()):
        frappe.throw("Cette adresse e-mail n’est pas valable.")
    valeur = ""
    if cint(demandee) and matricule and str(matricule).strip():
        valeur = identite(matricule)[1]
        if not valeur:
            frappe.throw("Tapez le matricule fiscal (des chiffres puis une lettre, ex. 1234567 A/B/M/000) ou le CIN (8 chiffres).")
    doc = _ligne(commande)
    if cint(demandee):
        doc = inscrire(commande, O_TECHNICIEN, tache=tache, email=email, matricule=valeur or None, sans_email=sans_email)
        _noter_sur_la_fiche(doc.client, valeur, email, tache)
    elif doc and doc.origine == O_TECHNICIEN and doc.etat in OUVERTS and not doc.facture and not cint(dette):
        frappe.delete_doc(DOCTYPE, doc.name, ignore_permissions=True, force=True)
        doc = None
    elif cint(dette) and (doc is None or (doc.etat in OUVERTS and not doc.facture)):
        doc = doc or inscrire(commande, O_TECHNICIEN, tache=tache)
        _poser(doc, SANS_FACTURE, detail="%s a répondu : le client ne demande pas de facture." % frappe.utils.get_fullname(frappe.session.user))
        doc.flags.ignore_permissions = True
        doc.save()
    return dict(_resume_pour_technicien(commande, doc), applicable=True, commande=commande)


def commandes_en_dette() -> dict:
    """{commande: reste dû} des commandes d'entretien ou de réparation encore en dette aujourd'hui (suivi des dettes)."""
    from customization_app import rapport_prime

    dettes = {c: flt(v.get("montant")) for c, v in rapport_prime._dettes_ouvertes().items() if flt(v.get("montant")) > 0.009}
    if not dettes:
        return {}
    liees = set(frappe.get_all(TACHE, filters={"commande_client": ["in", list(dettes)], "custom_type_dintervention": ["in", TYPES]},
                               pluck="commande_client"))
    return {c: m for c, m in dettes.items() if c in liees}


def reprise(par: str = "Reprise du 11/12/2026") -> dict:
    """SA DÉCISION du 11/12/2026 : au démarrage, « tout ce qui est encore en dette » entre dans le suivi — chaque
    commande d'entretien ou de réparation qui doit encore de l'argent, hors client de comptoir. Le passage fait le reste
    (facture et envoi si matricule fiscal, ligne chez Salma sinon). Rejouable : une commande déjà suivie est laissée."""
    from customization_app.badges_client import clients_de_passage

    passage_ = clients_de_passage()
    faites, deja = [], 0
    for commande in sorted(commandes_en_dette()):
        if frappe.db.exists(DOCTYPE, commande):
            deja += 1
            continue
        so = frappe.db.get_value("Sales Order", commande, ["customer", "docstatus"], as_dict=True)
        if not so or so.docstatus != 1 or so.customer in passage_ or not hors_b2b(so.customer):
            continue
        inscrire(commande, O_REPRISE, par=par)
        faites.append(commande)
    return {"inscrites": faites, "deja": deja}


# ── Le passage du matin ──────────────────────────────────────────────────────

def _creer_facture(commande: str) -> str:
    """Le geste « Créer → Facture » de la commande, validé : numéro, échéancier et avances suivent les règles habituelles."""
    from erpnext.selling.doctype.sales_order.sales_order import make_sales_invoice

    si = make_sales_invoice(commande, ignore_permissions=True)
    if not si.get("items"):
        frappe.throw("Rien à facturer sur cette commande.")
    si.allocate_advances_automatically = 1
    si.flags.ignore_permissions = True
    si.insert()
    si.submit()
    si.add_comment("Comment", "🧾 Facture créée automatiquement : le client l’a demandée après l’intervention (%s)." % commande)
    return si.name


def _envoyer_email(facture: str, adresse: str, commande: str, simule: bool) -> str:
    from customization_app import bons_email

    si = frappe.db.get_value("Sales Invoice", facture, ["custom_numero_facture", "posting_date", "grand_total", "customer_name",
                                                         "customer"], as_dict=True)
    t = _tache(commande) or {}
    quoi = {"Entretien": "entretien", "Réparation": "réparation"}.get(t.get("custom_type_dintervention"), "")
    signature, telephones = bons_email._coordonnees()
    sujet, page = contenu_email(si.customer_name or si.customer, si.custom_numero_facture or facture, si.posting_date,
                                si.grand_total, reste_du(commande), quoi, telephones, signature)
    if simule:
        return "simulé (dev) vers %s" % adresse
    piece = frappe.attach_print("Sales Invoice", facture, print_letterhead=True, lang="fr")
    frappe.sendmail(recipients=[adresse], subject=sujet, message=page, attachments=[piece], reference_doctype="Sales Invoice",
                    reference_name=facture, add_unsubscribe_link=0)
    return "envoyé à %s" % adresse


def _envoyer_sms(doc, mobile: str, simule: bool) -> str:
    from customization_app import modeles_sms
    from customization_app.customize_erpnext.doctype.compagne_sms.compagne_sms import envoyer_sms_verifie

    if not doc.jeton:
        doc.jeton = _nouveau_jeton()
    texte = texte_sms(_lien(doc.jeton), (modeles_sms.textes().get("signature") or "Aqua World"))
    if not simule:
        envoyer_sms_verifie(mobile, texte, tentatives=2)
    doc.sms_le, doc.sms_numero, doc.sms_texte = now_datetime(), mobile, texte
    return ("simulé (dev) vers %s" if simule else "envoyé au %s") % mobile


def _poser(doc, etat: str, precision: str = "", detail: str = ""):
    doc.etat = etat
    doc.a_faire = a_faire(etat, precision)
    doc.detail = ("%s — %s" % (formatdate(nowdate(), "dd/MM/yyyy"), detail or precision or etat))[:900]


def traiter(doc, today=None, dry_run: bool = False, force: bool = False) -> dict:
    """Fait avancer UNE ligne. Rend {etat, action} ; `dry_run` : rien n'est créé ni envoyé, la ligne n'est pas écrite."""
    today = getdate(today or nowdate())
    simule = simulation()
    # Commande annulée PUIS supprimée : sa référence est retirée de la ligne (`annulation_commande`), et le champ est
    # obligatoire. Sans cela la ligne ne se fermait plus : une erreur chaque matin (SAL-ORD-2026-04969, 21/12/2026).
    so = frappe.db.get_value("Sales Order", doc.commande, ["customer", "transaction_date", "docstatus", "status", "grand_total"],
                             as_dict=True) if doc.commande else None
    resultat = {"commande": doc.commande or doc.name, "client": doc.client, "action": ""}

    def fin(etat, precision="", detail="", action=""):
        resultat.update(etat=etat, action=action or detail or precision or etat)
        if not dry_run:
            _poser(doc, etat, precision, detail)
            if not doc.commande:       # ni enregistrable (obligatoire), ni re-remplie (« une seule fois »)
                doc.db_set({"etat": doc.etat, "a_faire": doc.a_faire, "detail": doc.detail})
                return resultat
            doc.flags.ignore_permissions = True
            doc.save()
        return resultat

    if not so:
        return fin(SANS_FACTURE, detail="Commande supprimée : pas de facture.")
    if so.docstatus != 1 or so.status == "Closed":
        return fin(SANS_FACTURE, detail="Commande annulée ou fermée : pas de facture.")
    # « Au lendemain de la fermeture de la caisse » : jamais le jour même de la vente ni de la demande du technicien.
    if doc.origine == O_TECHNICIEN and not force:
        dernier = max(getdate(so.transaction_date), getdate(doc.demandee_le or so.transaction_date))
        if dernier >= today:
            resultat.update(etat=doc.etat, action="attend demain")
            return resultat
    if not hors_b2b(so.customer):
        return fin(SANS_FACTURE, detail="Client pro (B2B) : hors du périmètre de la facture demandée.")
    fiche = frappe.db.get_value("Customer", so.customer, ["tax_id", "custom_generation_facture_mensuelle"], as_dict=True) or {}
    if fiche.get("custom_generation_facture_mensuelle") == "Oui":
        return fin(SANS_FACTURE, detail="Client en facturation mensuelle : sa facture part avec le mois.")
    if not est_matricule(fiche.get("tax_id")):
        fiche_id = " ".join(str(fiche.get("tax_id") or "").split())
        note = ("La fiche porte « %s » : ce n’est pas un matricule fiscal." % fiche_id) if fiche_id else ""
        if doc.matricule_note and doc.matricule_note != fiche_id:
            note = ("%s Le technicien a noté : %s." % (note, doc.matricule_note)).strip()
        return fin(SANS_MATRICULE, precision=note, action="bloquée : pas de matricule fiscal")

    facture, brouillon = facture_de(doc.commande)
    if not facture:
        if brouillon:
            return fin(ECHEC, precision="Un brouillon de facture existe (%s) : le valider ou le supprimer." % brouillon)
        a_la_main = facture_a_la_main(so.customer, so.grand_total, so.transaction_date)
        if a_la_main:
            return fin(ECHEC, precision="Une facture du même montant existe déjà (%s), sans lien avec la commande : vérifier "
                                        "avant d’en refaire une." % a_la_main)
        bl = _bl_brouillon(doc.commande)
        if bl:
            return fin(A_FACTURER, precision="Le bon de livraison %s est encore en brouillon : le valider." % bl,
                       action="attend la validation du BL %s" % bl)
        resultat["creee"] = True
        if dry_run:
            resultat["facture"] = "(à créer)"
        else:
            facture = _creer_facture(doc.commande)
    if facture and not dry_run:
        doc.facture = facture
    resultat.setdefault("facture", facture)

    email, mobile = coordonnees(so.customer, doc.email_note)
    quoi = canal(True, email, mobile, bool(doc.sms_le))
    if not email and cint(doc.sans_email):
        # Le technicien l'a demandé sur place : le client n'a pas d'e-mail. Inutile de le lui redemander par SMS.
        return fin(SANS_COORDONNEES, precision="Le technicien a noté : le client n’a pas d’e-mail.",
                   detail="Facture %s prête ; le client n’a pas d’e-mail (noté par le technicien)." % (facture or ""),
                   action="bloquée : le client n’a pas d’e-mail")
    if quoi == "email":
        if dry_run:
            return fin(ENVOYEE, action="e-mail à %s" % email)
        etat_envoi = _envoyer_email(facture, email, doc.commande, simule)
        doc.envoyee_le, doc.envoyee_a = now_datetime(), email
        frappe.get_doc("Sales Invoice", facture).add_comment("Comment", "📧 Facture %s (demande du client)." % etat_envoi)
        return fin(ENVOYEE, detail="Facture %s : e-mail %s." % (facture, etat_envoi), action="e-mail %s" % etat_envoi)
    if quoi == "sms":
        if dry_run:
            return fin(SMS_ENVOYE, action="SMS au %s pour obtenir l’e-mail" % mobile)
        etat_envoi = _envoyer_sms(doc, mobile, simule)
        return fin(SMS_ENVOYE, detail="Facture %s prête, pas d’e-mail : SMS %s." % (facture, etat_envoi), action="SMS %s" % etat_envoi)
    if quoi == "attente_email":
        return fin(SMS_ENVOYE, precision="SMS parti le %s." % formatdate(doc.sms_le, "dd/MM/yyyy"),
                   action="attend l’e-mail du client")
    return fin(SANS_COORDONNEES, detail="Facture %s prête, mais ni e-mail ni mobile sur la fiche." % (facture or ""),
               action="bloquée : ni e-mail ni mobile")


def passage(dry_run: bool = False, today=None) -> dict:
    """Le passage du matin : chaque ligne ouverte avance d'un pas. Une panne sur une ligne n'arrête pas les autres."""
    today = getdate(today or nowdate())
    noms = frappe.get_all(DOCTYPE, filters={"etat": ["in", OUVERTS]}, pluck="name", order_by="demandee_le asc, creation asc")
    resume = {"lignes": len(noms), "factures": 0, "emails": 0, "sms": 0, "bloquees": 0, "echecs": 0, "simules": simulation(),
              "detail": []}
    de_suite = 0
    for nom in noms[:MAX_PAR_PASSAGE]:
        doc = frappe.get_doc(DOCTYPE, nom)
        avait_sms = bool(doc.sms_le)
        if not dry_run:
            frappe.db.savepoint("facture_demandee")
        try:
            r = traiter(doc, today, dry_run)
            if not dry_run:
                frappe.db.commit()
            resume["detail"].append(r)
            resume["factures"] += 1 if r.get("creee") else 0
            resume["emails"] += 1 if r.get("etat") == ENVOYEE else 0
            resume["sms"] += 1 if r.get("etat") == SMS_ENVOYE and not avait_sms else 0
            resume["bloquees"] += 1 if r.get("etat") in (SANS_MATRICULE, SANS_COORDONNEES, ECHEC) else 0
            de_suite = 0
        except Exception:
            resume["echecs"] += 1
            if not dry_run:
                frappe.db.rollback(save_point="facture_demandee")
                frappe.log_error(title="Facture demandée — %s" % nom, message=frappe.get_traceback())
                try:
                    frappe.db.set_value(DOCTYPE, nom, {"etat": ECHEC, "a_faire": a_faire(ECHEC, "Voir le journal des erreurs."),
                                                       "detail": frappe.get_traceback()[-600:]})
                    frappe.db.commit()
                except Exception:
                    frappe.db.rollback()
            resume["detail"].append({"commande": nom, "etat": ECHEC, "action": frappe.get_traceback().strip().splitlines()[-1][:200]})
            de_suite += 1
            if de_suite >= ECHECS_DE_SUITE:
                resume["arret"] = True
                break
    log("[Factures demandées] %d lignes, %d factures créées, %d e-mails, %d SMS, %d bloquées, %d échecs%s" % (
        resume["lignes"], resume["factures"], resume["emails"], resume["sms"], resume["bloquees"], resume["echecs"],
        " (simulé)" if resume["simules"] else ""))
    return resume


def run_cron():
    """Lundi–samedi, le matin (hooks.scheduler_events)."""
    passage()


# ── Le suivi (Salma, relance des paiements) ──────────────────────────────────

def _guard():
    if not set(ROLES_SUIVI) & set(frappe.get_roles()):
        frappe.throw("Accès réservé au suivi des factures.", frappe.PermissionError)


@frappe.whitelist()
def par_client(clients=None):
    """{client: [lignes]} des factures demandées encore utiles à voir dans le suivi des dettes : toutes les lignes
    ouvertes, et les factures envoyées dont la commande doit encore de l'argent."""
    if frappe.session.user == "Guest" or not frappe.has_permission("Sales Order", "read"):
        frappe.throw("Accès aux commandes requis.", frappe.PermissionError)
    if isinstance(clients, str):
        clients = frappe.parse_json(clients)
    filtres = {"etat": ["in", OUVERTS + (ENVOYEE,)]}
    if clients:
        filtres["client"] = ["in", list(clients)]
    rows = frappe.get_all(DOCTYPE, filters=filtres, limit_page_length=0, order_by="demandee_le asc",
                          fields=["commande", "client", "etat", "a_faire", "facture", "envoyee_le", "envoyee_a", "sms_le", "montant"])
    from customization_app import rapport_prime

    dettes = rapport_prime._dettes_ouvertes()
    # La facture est-elle FAITE ? Son numéro imprimé et sa date, pour que le suivi le dise sans ouvrir la ligne.
    for r in rows:
        if not r.facture:                      # facturée à la main avant le passage : elle est faite, pas encore envoyée
            r.facture = facture_de(r.commande)[0]
    faites = {f.name: f for f in frappe.get_all(
        "Sales Invoice", filters={"name": ["in", [r.facture for r in rows if r.facture] or [""]], "docstatus": 1},
        fields=["name", "custom_numero_facture", "posting_date"], limit_page_length=0)}
    sortie = {}
    for r in rows:
        r["reste"] = flt((dettes.get(r.commande) or {}).get("montant"))
        f = faites.get(r.facture) if r.facture else None
        r["faite"] = bool(f)
        r["numero"] = ((f.custom_numero_facture or f.name) if f else "") or ""
        r["facture_le"] = f.posting_date if f else None
        if r.etat == ENVOYEE and r["reste"] <= 0.009:
            continue
        sortie.setdefault(r.client, []).append(r)
    return sortie


@frappe.whitelist(methods=["POST"])
def renvoyer(nom):
    """Bouton « Renvoyer » de la ligne : après avoir complété la fiche (matricule, e-mail), on refait le pas tout de suite."""
    _guard()
    doc = frappe.get_doc(DOCTYPE, nom)
    if doc.etat == ENVOYEE:
        doc.envoyee_le = None                      # un renvoi demandé à la main repart vraiment
    r = traiter(doc, force=True)
    return {"etat": r.get("etat"), "action": r.get("action"), "simule": simulation()}


@frappe.whitelist(methods=["POST"])
def pas_de_facture(nom, motif=None):
    """Bouton « Pas de facture » : un particulier, ou une demande faite par erreur. La ligne sort de la liste."""
    _guard()
    doc = frappe.get_doc(DOCTYPE, nom)
    if doc.facture:
        frappe.throw("La facture %s existe déjà : cette ligne ne peut plus être retirée." % doc.facture)
    _poser(doc, SANS_FACTURE, detail="Pas de facture, décidé par %s%s." % (
        frappe.utils.get_fullname(frappe.session.user), (" : %s" % motif.strip()) if motif and motif.strip() else ""))
    doc.flags.ignore_permissions = True
    doc.save()
    return {"etat": doc.etat}


@frappe.whitelist(methods=["POST"])
def remise(nom, comment=None):
    """Bouton « Facture remise » : la facture a été donnée au client autrement (imprimée, WhatsApp). La ligne se ferme."""
    _guard()
    doc = frappe.get_doc(DOCTYPE, nom)
    if not doc.facture:
        frappe.throw("La facture n’existe pas encore : « Renvoyer » la crée d’abord.")
    qui = frappe.utils.get_fullname(frappe.session.user)
    doc.envoyee_le, doc.envoyee_a = now_datetime(), ("remise par %s%s" % (qui, (" — %s" % comment.strip()) if comment and comment.strip() else ""))[:140]
    _poser(doc, ENVOYEE, detail="Facture %s remise au client par %s." % (doc.facture, qui))
    doc.flags.ignore_permissions = True
    doc.save()
    return {"etat": doc.etat}


# ── La page publique /facture-email ──────────────────────────────────────────

def _par_jeton(c):
    c = str(c or "").strip().upper()
    if not c or len(c) != LONGUEUR_JETON or any(s not in ALPHABET_JETON for s in c):
        return None
    nom = frappe.db.get_value(DOCTYPE, {"jeton": c}, "name")
    return frappe.get_doc(DOCTYPE, nom) if nom else None


def etat_page(c) -> dict:
    """Ce que la page montre. Un lien inconnu ou une facture déjà partie : rien de la fiche n'est montré."""
    doc = _par_jeton(c)
    if not doc or doc.etat not in (SMS_ENVOYE, ENVOYEE):
        return {"valide": False}
    return {"valide": True, "nom": doc.nom_client or "", "fait": doc.etat == ENVOYEE or bool(doc.email_confirme_le)}


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=20, seconds=60 * 60)
def confirmer_email(c=None, email=None):
    """Le client donne son e-mail : il est noté sur la ligne (et sur sa fiche si elle n'en a pas), la facture part."""
    from customization_app import bons_email

    doc = _par_jeton(c)
    if not doc or doc.etat != SMS_ENVOYE:
        return {"valide": False}
    adresse = bons_email.premiere_adresse(str(email or "").strip()[:140])
    if not adresse:
        return {"valide": True, "fait": False, "erreur": "adresse"}
    doc.email_note, doc.email_confirme_le = adresse, now_datetime()
    doc.detail = ("%s — e-mail donné par le client : %s" % (formatdate(nowdate(), "dd/MM/yyyy"), adresse))[:900]
    doc.flags.ignore_permissions = True
    doc.save()
    if not (frappe.db.get_value("Customer", doc.client, "email_id") or "").strip():
        frappe.db.set_value("Customer", doc.client, "email_id", adresse, update_modified=False)
    frappe.db.commit()
    frappe.enqueue("customization_app.facture_demandee.envoyer_apres_confirmation", queue="short", nom=doc.name,
                   enqueue_after_commit=True)
    return {"valide": True, "fait": True}


def envoyer_apres_confirmation(nom):
    doc = frappe.get_doc(DOCTYPE, nom)
    if doc.etat == SMS_ENVOYE:
        traiter(doc, force=True)
        frappe.db.commit()
