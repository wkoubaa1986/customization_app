"""Modèles des SMS automatiques — rappel de la veille (20:00) et relance entretien (10:00).

Jusqu'au 03/10/2026, ces textes étaient figés dans le code (rappel_rdv.py, relance_maintenance_sms.py) : seuls
les numéros et le lien de la boutique se réglaient (Responsable Relance). Ils vivent désormais dans le réglage
« Config Modeles SMS », avec les textes historiques comme valeurs par défaut : un champ vide = le texte d'origine,
et un site qui n'a jamais enregistré le réglage envoie exactement ce qu'il envoyait avant.

RÈGLE DE RENDU : une balise inconnue reste telle quelle ; une LIGNE dont toutes les balises sont vides disparaît
(pas de « Technicien : . » quand la tâche n'a pas d'employé, pas de ligne de coût quand le tarif est inconnu).

GSM-7 : un seul caractère hors alphabet GSM 03.38 bascule tout le SMS en unicode (67 caractères par segment au
lieu de 153). `analyser` dit ce que coûte un texte avant de l'enregistrer ; les textes par défaut sont sans accent
sauf é è à ù, qui font partie de l'alphabet GSM.
"""
from __future__ import annotations

import math
import re

import frappe
from frappe import _

DOCTYPE = "Config Modeles SMS"

DEFAUTS = {
    "signature": "Aqua World - 98511119",
    "avertissement_horaire": "Horaire indicatif, il peut varier dans la journee.",
    "rappel_rdv": "Bonsoir {nom_client},\n"
                  "Rappel : {type} demain {date} vers {heure}. {avertissement}\n"
                  "Technicien : {technicien}.\n"
                  "{signature}",
    "rappel_livraison": "Bonsoir {nom_client},\n"
                        "Votre commande sera livree demain {date} vers {heure}. {avertissement}\n"
                        "Livreur : {technicien}.\n"
                        "{signature}",
    "avis_aramex": "Bonsoir {nom_client},\n"
                   "Votre commande a ete remise aujourd'hui a ARAMEX pour livraison.\n"
                   "{ligne_suivi}\n"
                   "{signature}",
    "aramex_ligne_suivi": "N de suivi : {bordereau}.",
    "aramex_sans_suivi": "Le numero de suivi vous sera communique.",
    "relance_entretien": "Bonjour {nom_client},{voeux}\n"
                         "Rappel: La maintenance de {appareil} est arrivée à échéance.{promo}\n"
                         "Cout main-d'oeuvre: {cout} DT. Ce tarif exclut les filtres de remplacement, "
                         "facturés séparément selon entretien.\n"
                         "{suite}",
    "relance_rdv_en_ligne": "Prenez RDV en ligne: {lien_rdv}\nOu appelez le {telephones}.",
    "relance_sans_lien": "Pour planifier votre entretien, contactez-nous au {telephones}.",
    "relance_hors_secteur": "Commandez vos filtres directement sur notre site :\n{lien_boutique}\n"
                            "Ou contactez-nous au {telephones} pour passer votre commande",
    # 15/10/2026 : un SMS par an aux clients sortis de la relance (« À requalifier ») — voir Maintenance/sms_reveil.
    "sms_reveil": "Bonjour {nom_client},\n"
                  "cela fait plus d'un an que {appareil} n'a pas ete entretenu. Un entretien regulier garantit la qualite de votre eau.\n"
                  "{suite}\n"
                  "{signature}",
    # 04/12/2026 : bons de réduction (bons_reduction) — excuse pour un retard, bon offert (relance, geste commercial).
    "bon_excuse": "Bonjour {nom_client},\n"
                  "Toutes nos excuses pour le retard de notre equipe. Pour nous faire pardonner : {reduction} "
                  "sur votre prochain entretien, jusqu'au {date}. Bon {code}.\n"
                  "{signature}",
    "bon_offert": "Bonjour {nom_client},\n"
                  "Aqua World vous offre {reduction} sur votre prochain entretien, jusqu'au {date}. Bon {code}.\n"
                  "Prenez RDV en ligne: {lien_rdv}\n"
                  "{signature}",
    # 05/12/2026 : bon de fidélité (bon_fidelite) — remerciement d'un client « Fiable » qui vient de payer un entretien.
    "bon_fidelite": "Bonjour {nom_client},\n"
                    "Merci de votre fidelite ! {reduction} sur votre prochain entretien, jusqu'au {date}. "
                    "Bon {code}.\n"
                    "{signature}",
    # 05/12/2026 : offre du site (offre_site) — client hors secteur dont les filtres sont dus, rien commandé après 2 SMS.
    "offre_site": "Bonjour {nom_client},\n"
                  "Vos filtres sont a changer : -{pourcent}% sur notre site, code {code} a saisir dans le panier, "
                  "jusqu'au {date}.\n"
                  "{lien_boutique}\n"
                  "{signature}",
    # 05/12/2026 : campagne « jamais commandé » (offre_site) — un code du site. « Prochaine commande », pas « 1re » (son
    # « oui » du 05/12/2026) : 657 fiches viennent de l'ancienne base et 376 ont déjà passé une commande annulée depuis.
    # Un seul SMS (≤ 160 caractères) tant que le nom ne dépasse pas 29 lettres (94 % des clients visés, mesure du
    # 05/12/2026) : pas de signature, le nom de la maison est dans la phrase. Plus de mille envois : chaque segment compte.
    "campagne_site": "Bonjour {nom_client},\n"
                     "Aqua World : -{pourcent}% sur votre prochaine commande, code {code} au panier, jusqu'au {date}.\n"
                     "{lien_boutique}",
    # 05/12/2026 : relances automatiques des clients pros (relances_pro) — un message selon la situation du client dans
    # « Clients Pro ». {offre} = la phrase « pro_offre » quand un code est offert, rien sinon ; une ligne vide est retirée.
    "pro_retard": "Bonjour {nom_client},\n"
                  "Cela fait {jours} jours sans commande chez Aqua World. Vos prix pro : {lien_fiche}\n"
                  "{contact}",
    "pro_palier": "Bonjour {nom_client},\n"
                  "Il vous manque {manque} DT HT d'achats avant le {date} pour passer a {taux}% de ristourne Aqua World.\n"
                  # Barème « sur tout le montant » seulement : la ligne tombe quand il n'y a pas de montant à annoncer.
                  "Vous aurez alors {gain} DT de ristourne sur tous vos achats de l'annee.\n"
                  "{lien_fiche}",
    "pro_bienvenue": "Bonjour {nom_client},\n"
                     "Votre compte pro Aqua World est ouvert, vos prix pro : {lien_fiche}\n"
                     "{offre}",
    "pro_perdu": "Bonjour {nom_client},\n"
                 "Cela fait longtemps ! Vos prix pro Aqua World : {lien_fiche}\n"
                 "{offre}",
    "pro_offre": "-{pourcent}% sur votre prochaine commande, code {code}, jusqu'au {date}.",
    # 04/12/2026 : 3e SMS de relance d'entretien (relance_bon), 14 jours après le 2e — avec un bon, ou le même sans bon.
    "relance_bon": "Bonjour {nom_client},\n"
                   "L'entretien de {appareil} attend toujours. Pour vous : {reduction}, jusqu'au {date}. Bon {code}.\n"
                   "{suite}\n"
                   "{signature}",
    "relance_rappel": "Bonjour {nom_client},\n"
                      "L'entretien de {appareil} attend toujours.\n"
                      "{suite}\n"
                      "{signature}",
    # 06/12/2026 : SMS d'avis du lendemain d'un entretien payé (avis_entretien). UN seul SMS tant que le nom ne dépasse
    # pas 29 lettres : pas de signature, le nom de la maison est dans la phrase ; le lien fait à lui seul 54 signes.
    "avis_entretien": "Bonjour {nom_client},\n"
                      "Aqua World : votre entretien s'est bien passe ? Dites-le-nous :\n"
                      "{lien_avis}",
}

BALISES = {
    "rappel_rdv": "{nom_client} {type} {date} {heure} {avertissement} {technicien} {signature}",
    "rappel_livraison": "{nom_client} {date} {heure} {avertissement} {technicien} {signature}",
    "avis_aramex": "{nom_client} {ligne_suivi} {signature}",
    "aramex_ligne_suivi": "{bordereau}",
    "relance_entretien": "{nom_client} {voeux} {appareil} {promo} {cout} {suite}",
    "relance_rdv_en_ligne": "{lien_rdv} {telephones}",
    "relance_sans_lien": "{telephones}",
    "relance_hors_secteur": "{lien_boutique} {telephones}",
    "sms_reveil": "{nom_client} {appareil} {suite} {signature}",
    "bon_excuse": "{nom_client} {reduction} {date} {code} {signature}",
    "bon_offert": "{nom_client} {reduction} {date} {code} {lien_rdv} {signature}",
    "bon_fidelite": "{nom_client} {reduction} {date} {code} {signature}",
    "offre_site": "{nom_client} {pourcent} {code} {date} {lien_boutique} {signature}",
    "campagne_site": "{nom_client} {pourcent} {code} {date} {lien_boutique} {signature}",
    "pro_retard": "{nom_client} {jours} {lien_fiche} {contact} {signature}",
    "pro_palier": "{nom_client} {manque} {taux} {date} {gain} {lien_fiche} {contact} {signature}",
    "pro_bienvenue": "{nom_client} {lien_fiche} {offre} {contact} {signature}",
    "pro_perdu": "{nom_client} {lien_fiche} {offre} {contact} {signature}",
    "pro_offre": "{pourcent} {code} {date}",
    "relance_bon": "{nom_client} {appareil} {reduction} {date} {code} {suite} {signature}",
    "relance_rappel": "{nom_client} {appareil} {suite} {signature}",
    "avis_entretien": "{nom_client} {lien_avis} {signature}",
}

_BALISE = re.compile(r"\{(\w+)\}")


def rendre(modele: str, valeurs: dict) -> str:
    """Remplace les balises ligne par ligne. PURE. Une balise inconnue reste écrite ; une ligne dont toutes les
    balises sont vides (None, "") est retirée ; une balise multi-lignes (ex. {suite}) s'étale normalement."""
    def vide(v):
        return v is None or (isinstance(v, str) and not v.strip())
    lignes = []
    for ligne in (modele or "").split("\n"):
        noms = [n for n in _BALISE.findall(ligne) if n in valeurs]
        if noms and all(vide(valeurs[n]) for n in noms):
            continue
        lignes.append(_BALISE.sub(lambda m: "" if m.group(1) in valeurs and vide(valeurs[m.group(1)])
                                  else (str(valeurs[m.group(1)]) if m.group(1) in valeurs else m.group(0)), ligne))
    return "\n".join(lignes)


def textes() -> dict:
    """Les modèles en vigueur : réglage s'il est rempli, texte d'origine sinon. Lit tabSingles directement
    (un Single jamais enregistré ne porte aucune valeur) et ne lève jamais : sans base (tests purs), les défauts."""
    out = dict(DEFAUTS)
    try:
        if getattr(frappe.local, "db", None):
            for champ, valeur in frappe.db.sql("select field, value from tabSingles where doctype = %s", (DOCTYPE,)):
                if champ in DEFAUTS and (valeur or "").strip():
                    out[champ] = valeur
    except Exception:
        pass
    return out


# ------------------------------------------------------------------ GSM-7

GSM_BASE = ("@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡"
            "ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà")
GSM_EXTENSION = "^{}\\[~]|€"


def analyser(texte: str) -> dict:
    """Ce que coûte un SMS : après translittération (compagne_sms), caractères hors GSM restants, longueur,
    nombre de segments, et si le message part en unicode. PURE (hors import)."""
    from customization_app.customize_erpnext.doctype.compagne_sms.compagne_sms import normaliser_sms
    t = normaliser_sms(texte or "")
    hors = sorted({c for c in t if c not in GSM_BASE and c not in GSM_EXTENSION})
    unicode_ = bool(hors)
    longueur = len(t) if unicode_ else sum(2 if c in GSM_EXTENSION else 1 for c in t)
    simple, multi = (70, 67) if unicode_ else (160, 153)
    segments = 0 if not t else (1 if longueur <= simple else math.ceil(longueur / multi))
    return {"longueur": longueur, "segments": segments, "unicode": unicode_, "hors_gsm": hors, "texte": t}


# ------------------------------------------------------------------ API du réglage

def _modeles_demandes(modeles) -> dict:
    """Les textes du formulaire (non enregistrés) par-dessus ceux en vigueur ; vide = défaut."""
    base = textes()
    brut = frappe.parse_json(modeles) if isinstance(modeles, str) else (modeles or {})
    for champ in DEFAUTS:
        if champ in brut:
            base[champ] = brut[champ] if (brut.get(champ) or "").strip() else DEFAUTS[champ]
    return base


@frappe.whitelist()
def defauts():
    frappe.only_for(("System Manager", "Maintenance Manager", "Sales Manager"))
    return DEFAUTS


@frappe.whitelist()
def apercu(modeles=None):
    """Chaque message rendu sur des données réelles quand il y en a (prochaine tâche de chaque type), sinon sur
    un exemple, avec son coût en segments. Rien n'est envoyé ni enregistré."""
    frappe.only_for(("System Manager", "Maintenance Manager", "Sales Manager"))
    from customization_app import rappel_rdv as R
    T = _modeles_demandes(modeles)
    out = []

    def tache_exemple(filtres, libelle):
        t = (frappe.get_all(R.DOCTYPE_TACHE, filters=dict(filtres, starts_on=[">=", frappe.utils.nowdate()]),
                            fields=["*"], order_by="starts_on asc", limit=1)
             or frappe.get_all(R.DOCTYPE_TACHE, filters=filtres, fields=["*"], order_by="starts_on desc", limit=1))
        return (t[0], "%s — %s (%s)" % (libelle, t[0].get("nom_client") or t[0].name, t[0].name)) if t else (None, libelle + " — exemple")

    t, titre = tache_exemple({"status": "Open", "custom_type_dintervention": ["in", list(R.TYPES_RAPPELES)]}, _("Rappel de rendez-vous"))
    out.append({"champ": "rappel_rdv", "titre": titre, "texte": R.message_rendez_vous(t, T) if t else rendre(T["rappel_rdv"], {
        "nom_client": "Ahmed Farhat", "type": "Entretien", "date": "04/10", "heure": "09:30", "avertissement": T["avertissement_horaire"],
        "technicien": "Jamel Aloui - 51511918", "signature": T["signature"]})})
    t, titre = tache_exemple({"custom_type_dintervention": R.TYPE_LIVRAISON}, _("Rappel de livraison"))
    out.append({"champ": "rappel_livraison", "titre": titre, "texte": R.message_livraison(t, T) if t else rendre(T["rappel_livraison"], {
        "nom_client": "Ahmed Farhat", "date": "04/10", "heure": "08:30", "avertissement": T["avertissement_horaire"],
        "technicien": "Hedi ibidhii - 98511119", "signature": T["signature"]})})
    t, titre = tache_exemple({"custom_type_dintervention": R.TYPE_LIVRAISON, "status": "Completed", "commande_client": ["is", "set"]},
                             _("Avis de remise Aramex"))
    bordereau = R._bordereau_aramex(t["commande_client"]) if t else "41234567890"
    out.append({"champ": "avis_aramex", "titre": titre, "texte": R.message_aramex(t or {"nom_client": "Ahmed Farhat"}, bordereau, T)})

    from customization_app.Maintenance import relance_maintenance_sms as M
    try:
        lien_boutique, phones = M.get_relance_config()
        telephones = M._format_phones_for_message(phones)
    except Exception:
        lien_boutique, telephones = "https://aquaworld.tn", "98 511 119"
    try:
        cout = M.get_price_for_item("M-E-OD", "Vente standard")
    except Exception:
        cout = None
    lien_rdv = frappe.utils.get_url("/rdv")
    for champ, titre, kw in (("relance_rdv_en_ligne", _("Relance entretien — client de nos secteurs, portail ouvert"), dict(secteur="Secteur 1", lien_rdv=lien_rdv)),
                             ("relance_sans_lien", _("Relance entretien — client de nos secteurs, portail fermé"), dict(secteur="Secteur 1", lien_rdv="")),
                             ("relance_hors_secteur", _("Relance entretien — hors secteur, sans partenaire"), dict(secteur="Hors Secteur", lien_rdv=""))):
        out.append({"champ": champ, "titre": titre, "texte": M.message_relance(
            T, nom_client="Ahmed Farhat", appareil="votre osmoseur", cout=cout, telephones=telephones, lien_boutique=lien_boutique, **kw)})
    # Nos clients en zone partenaire (Sousse, Monastir, Mahdia…) reçoivent EXACTEMENT le message de nos secteurs (décision 03/10/2026).
    out[-3]["titre"] = _("Relance entretien — nos secteurs ou zone partenaire, portail ouvert")
    out[-2]["titre"] = _("Relance entretien — nos secteurs, secours si le portail est désactivé")
    for m in out:
        m["analyse"] = analyser(m["texte"])
    return out
