"""E-mail des bons et des offres, EN PLUS du SMS (05/12/2026).

SA DÉCISION : « on va envoyer par SMS et e-mail les bons et les offres — ajoute l'envoi d'e-mail en parallèle du SMS
lorsque c'est faisable ». Faisable = la fiche client porte une adresse e-mail valable (un client sur cinq le 03/12/2026 ;
26 des 277 « Fiable »). Le SMS reste le message principal : l'e-mail le double, il ne le remplace jamais, et un e-mail
qui ne part pas ne retire ni le bon ni le SMS.

Qui l'envoie : `bons_reduction.offrir` (bon à la main, bon de fidélité) et `relance_bon.envoyer` (3e rappel d'entretien,
avec ou sans bon — les deux groupes de l'essai reçoivent l'e-mail, sinon on mesurerait l'e-mail et non le bon).
Un client qui refuse les SMS ne reçoit pas l'e-mail non plus (même refus). Chaque e-mail porte un lien « ne plus
recevoir » (désinscription de Frappe, rattachée à la fiche client) : celui qui clique n'en reçoit plus.

⛔ DEV : la base de dev porte les vraies adresses. Rien ne part en developer_mode (même garde que les SMS), en plus du
`mute_emails` du site.

`contenu_bon` et `contenu_relance` sont PURES (hors traduction).
"""
from __future__ import annotations

import frappe
from frappe.utils import escape_html, formatdate

MOTIF_EXCUSE = "Excuse pour un retard"
MOTIF_FIDELITE = "Fidélité"
DESINSCRIPTION = "Ne plus recevoir nos offres par e-mail"


# ── Fonctions pures ──────────────────────────────────────────────────────────

def _page(titre: str, paragraphes: list, carte: str, suite: str, signature: str, telephones: str) -> str:
    """Une page simple, lisible sur téléphone, sans image (les messageries les bloquent)."""
    corps = "".join('<p style="margin:0 0 14px">%s</p>' % p for p in paragraphes if p)
    pied = escape_html(signature or "Aqua World")
    if telephones:
        pied += " — " + escape_html(telephones)
    return (
        '<div style="max-width:520px;margin:0 auto;font-family:Arial,Helvetica,sans-serif;font-size:15px;line-height:1.5;color:#1f2937">'
        '<h2 style="font-size:19px;margin:0 0 16px;color:#0f4c81">%s</h2>%s%s%s'
        '<p style="margin:22px 0 0;font-size:13px;color:#6b7280">%s</p></div>' % (escape_html(titre), corps, carte, suite, pied))


def _carte(code: str, reduction: str, fin) -> str:
    return (
        '<div style="margin:0 0 16px;padding:14px 16px;border:2px dashed #16a34a;border-radius:10px;background:#f0fdf4">'
        '<div style="font-size:13px;color:#166534">Votre bon</div>'
        '<div style="font-size:22px;font-weight:700;letter-spacing:1px;color:#14532d">%s</div>'
        '<div style="margin-top:4px"><b>%s</b> sur votre prochain entretien</div>'
        '<div style="font-size:13px;color:#166534">Valable jusqu’au %s</div></div>' % (
            escape_html(code), escape_html(reduction), escape_html(formatdate(fin, "dd/MM/yyyy"))))


def _rendez_vous(lien_rdv: str, telephones: str) -> str:
    if lien_rdv:
        return ('<p style="margin:0 0 14px"><a href="%s" style="display:inline-block;padding:10px 18px;border-radius:8px;'
                'background:#0f4c81;color:#ffffff;text-decoration:none;font-weight:700">Prendre rendez-vous</a></p>' % escape_html(lien_rdv))
    if telephones:
        return '<p style="margin:0 0 14px">Pour prendre rendez-vous, appelez-nous au %s.</p>' % escape_html(telephones)
    return ""


def contenu_bon(motif: str, nom_client: str, reduction: str, fin, code: str, lien_rdv: str = "", telephones: str = "",
                signature: str = "", complet: bool = False) -> tuple[str, str]:
    """(sujet, page) de l'e-mail d'un bon offert. PURE. `reduction` : « 10 DT de réduction » / « la main d’œuvre offerte »."""
    nom = " ".join(str(nom_client or "").split())
    if motif == MOTIF_EXCUSE:
        sujet, titre = "Toutes nos excuses — un bon pour votre prochain entretien", "Toutes nos excuses"
        phrase = "Toutes nos excuses pour le retard de notre équipe. Pour nous faire pardonner, voici un bon."
    elif motif == MOTIF_FIDELITE:
        sujet, titre = "Merci de votre fidélité — un bon pour votre prochain entretien", "Merci de votre fidélité !"
        phrase = "Vous faites entretenir votre appareil régulièrement chez nous : merci. Voici un bon pour la prochaine fois."
    else:
        sujet, titre = "Aqua World vous offre un bon pour votre prochain entretien", "Un bon pour votre prochain entretien"
        phrase = "Aqua World vous offre un bon de réduction sur votre prochain entretien."
    usage = "Vous n’avez rien à faire : le bon est retiré tout seul de la main d’œuvre de votre prochain entretien."
    if complet:                                      # entretien_complet : la condition est dite en clair
        usage += (" Il vaut pour un entretien complet : le jour de la visite, le technicien vous indique les filtres "
                  "à changer, et le bon s’applique quand ils sont tous changés.")
    return sujet, _page(titre, ["Bonjour %s," % escape_html(nom), phrase], _carte(code, reduction, fin),
                        '<p style="margin:0 0 14px">%s</p>' % usage + _rendez_vous(lien_rdv, telephones), signature, telephones)


def contenu_relance(nom_client: str, appareil: str, reduction: str = "", fin=None, code: str = "", lien_rdv: str = "",
                    telephones: str = "", signature: str = "") -> tuple[str, str]:
    """(sujet, page) du 3e rappel d'entretien. PURE. Avec `code` : le bon y est ; sans : le même rappel, sans bon."""
    nom = " ".join(str(nom_client or "").split())
    phrase = "L’entretien de %s attend toujours." % escape_html(appareil or "votre appareil")
    if code:
        sujet = "L’entretien de votre appareil attend — un bon pour vous"
        carte = _carte(code, reduction, fin)
        suite = '<p style="margin:0 0 14px">Le bon est retiré tout seul de la main d’œuvre de cet entretien.</p>'
    else:
        sujet, carte, suite = "L’entretien de votre appareil attend toujours", "", ""
    return sujet, _page("Votre entretien attend", ["Bonjour %s," % escape_html(nom), phrase], carte,
                        suite + _rendez_vous(lien_rdv, telephones), signature, telephones)


def contenu_offre_site(nom_client: str, reduction: str, fin, code: str, lien_boutique: str = "", telephones: str = "",
                       signature: str = "") -> tuple[str, str]:
    """(sujet, page) de l'offre du site d'un client hors secteur (offre_site). PURE. `reduction` : « 10 % sur une
    commande du site »."""
    nom = " ".join(str(nom_client or "").split())
    carte = (
        '<div style="margin:0 0 16px;padding:14px 16px;border:2px dashed #16a34a;border-radius:10px;background:#f0fdf4">'
        '<div style="font-size:13px;color:#166534">Votre code</div>'
        '<div style="font-size:22px;font-weight:700;letter-spacing:1px;color:#14532d">%s</div>'
        '<div style="margin-top:4px"><b>%s</b></div>'
        '<div style="font-size:13px;color:#166534">Valable jusqu’au %s, une seule fois</div></div>' % (
            escape_html(code), escape_html(reduction), escape_html(formatdate(fin, "dd/MM/yyyy"))))
    bouton = ('<p style="margin:0 0 14px"><a href="%s" style="display:inline-block;padding:10px 18px;border-radius:8px;'
              'background:#0f4c81;color:#ffffff;text-decoration:none;font-weight:700">Commander sur le site</a></p>'
              % escape_html(lien_boutique)) if lien_boutique else ""
    # Le champ « code promo » du site n'existe que dans le PANIER, pas sur la page de commande (session du site, 05/12/2026).
    usage = ('<p style="margin:0 0 14px">Saisissez ce code dans votre <b>panier</b>, avant de passer à la page de commande. '
             'La réduction s’applique aussi aux frais de livraison.</p>')
    return ("Vos filtres sont à changer — un code de réduction pour vous",
            _page("Vos filtres sont à changer", ["Bonjour %s," % escape_html(nom),
                                                 "Il est temps de remplacer les filtres de votre appareil. Pour vous, un code de réduction sur notre site."],
                  carte, usage + bouton, signature, telephones))


def contenu_campagne(nom_client: str, reduction: str, fin, code: str, lien_boutique: str = "", telephones: str = "",
                     signature: str = "") -> tuple[str, str]:
    """(sujet, page) de la campagne « jamais commandé » (offre_site) : un code du site pour la prochaine commande. PURE."""
    _sujet, page = contenu_offre_site(nom_client, reduction, fin, code, _lien_complet(lien_boutique), telephones, signature)
    page = page.replace("Vos filtres sont à changer", "Un code de réduction pour votre prochaine commande").replace(
        "Il est temps de remplacer les filtres de votre appareil. Pour vous, un code de réduction sur notre site.",
        "Aqua World vous offre un code de réduction pour votre prochaine commande sur notre site. "
        "Vous pouvez aussi nous le donner par téléphone.")
    return "Aqua World vous offre un code de réduction pour votre prochaine commande", page


def _lien_complet(lien: str) -> str:
    lien = (lien or "").strip()
    return lien if not lien or lien.startswith(("http://", "https://")) else "https://" + lien


# ── Envoi ────────────────────────────────────────────────────────────────────

def premiere_adresse(brut: str | None) -> str | None:
    """La première adresse valable d'un champ qui peut en porter plusieurs (« a@x.tn, b@y.tn ») ou n'importe quoi."""
    for morceau in str(brut or "").replace(";", ",").split(","):
        bonne = frappe.utils.validate_email_address(morceau.strip()) if morceau.strip() else ""
        if bonne:
            return bonne.strip()
    return None


def adresse(client: str | None) -> str | None:
    """L'adresse e-mail de la fiche client, si elle est valable."""
    if not client:
        return None
    brut = (frappe.db.get_value("Customer", client, "email_id") or "").strip()
    return premiere_adresse(brut)


def simulation() -> bool:
    from customization_app.customize_erpnext.doctype.compagne_sms.compagne_sms import simulation_dev

    return simulation_dev()


def envoyer(client: str, sujet: str, page: str) -> dict:
    """{etat, adresse}. Ne lève jamais : l'e-mail double le SMS, il ne doit rien bloquer. L'e-mail part par la file
    d'envoi de Frappe (compte sortant par défaut)."""
    a = adresse(client)
    if not a:
        return {"etat": "pas d'e-mail sur la fiche", "adresse": None}
    if simulation():
        return {"etat": "simulé (dev) vers %s" % a, "adresse": a}
    try:
        frappe.sendmail(recipients=[a], subject=sujet, message=page, reference_doctype="Customer", reference_name=client,
                        unsubscribe_message=DESINSCRIPTION)
        return {"etat": "envoyé à %s" % a, "adresse": a}
    except Exception:
        frappe.log_error(title="Bon de réduction — e-mail non parti", message=frappe.get_traceback())
        return {"etat": "échec de l'envoi à %s" % a, "adresse": a}


def parti(envoi: dict | None) -> bool:
    return str((envoi or {}).get("etat") or "").startswith(("envoyé", "simulé"))


def _coordonnees() -> tuple[str, str]:
    """(signature, nos numéros) — comme les SMS. Sans réglage : la signature seule."""
    from customization_app import modeles_sms

    signature = modeles_sms.textes().get("signature") or "Aqua World"
    try:
        from customization_app.Maintenance.relance_maintenance_sms import _format_phones_for_message, get_relance_config

        _site, phones = get_relance_config()
        return signature, _format_phones_for_message(phones or [])
    except Exception:
        return signature, ""


def envoyer_bon(doc) -> dict:
    """L'e-mail d'un bon qui vient d'être offert ; note l'envoi sur le bon."""
    from customization_app import bons_reduction as B

    try:
        lien = frappe.utils.get_url("/rdv")
    except Exception:
        lien = ""
    signature, telephones = _coordonnees()
    complet = bool(frappe.utils.cint(doc.get(B.CHAMP_COMPLET)))
    sujet, page = contenu_bon(doc.motif, doc.nom_client or doc.client, B.texte_reduction(doc.type_reduction, doc.montant),
                              doc.valable_jusquau, doc.name, lien, telephones, signature, complet=complet)
    envoi = envoyer(doc.client, sujet, page)
    noter_sur_le_bon(doc.name, envoi)
    return envoi


def noter_sur_le_bon(bon: str, envoi: dict):
    from customization_app import bons_reduction as B

    if parti(envoi) and frappe.get_meta(B.DOCTYPE).has_field("email_envoye_le"):
        frappe.db.set_value(B.DOCTYPE, bon, {"email_envoye_le": frappe.utils.now_datetime(), "email_a": envoi.get("adresse")})
