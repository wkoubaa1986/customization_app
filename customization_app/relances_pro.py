"""Relances AUTOMATIQUES des clients pros (05/12/2026) — par SMS, et par e-mail quand la fiche a une adresse.

SA DEMANDE : « je veux ajouter une autre campagne pour les comptes pros, techniciens ou autres, par SMS et e-mail, qui
se lance automatiquement » ; après ma proposition lue sur l'écran « Clients Pro » : « oui vas-y, paramètre ça aussi dans
Clients Pro ». Mesure du 05/12/2026 (copie de prod du 03/12) : 219 pros, 24 actifs à l'heure, 61 en retard (233 000 DT
des 326 000 DT vendus en 12 mois), 31 perdus, 103 qui n'ont jamais acheté ; 212 mobiles, 32 e-mails.

Pas de bouton : chaque matin (relance_bon.run_cron), la SITUATION du client dans « Clients Pro » (clients_b2b : rythme,
alertes, paliers de ristourne) décide du message, un seul à la fois :
  1. « Palier de ristourne » — il lui manque peu pour le palier suivant : « Il vous manque 521 DT… ». Sans remise.
  2. « Jamais acheté »      — présentation de l'espace pro, avec un code de première commande (réglable, 0 = sans).
  3. « Perdu »              — a déjà acheté, rien depuis 12 mois : reconquête, avec un code (réglable, 0 = sans).
  4. « En retard »          — silence plus long que 1,5 × son rythme ET d'au moins 30 jours (réglable) : « Cela fait
                              N jours… ». Sans remise.
Le code est celui de l'offre du site (offre_site : bon « Pourcentage sur le site », utilisable sur le site et sur une
commande saisie ici, JAMAIS sur l'installation).

GARDE-FOUS : jamais deux messages au même client en moins de N jours (30) ; « En retard » une fois par silence (le
suivant attend une nouvelle livraison) ; « Palier » une fois par palier et par année ; « Jamais acheté » / « Perdu » pas
deux fois en moins de 6 mois ; rien pour un client au badge « Attention impayé » ou « Mauvais payeur », ni pour qui refuse
les SMS ; N messages par jour au plus, les plus gros clients d'abord ; un passage s'arrête après 3 échecs de suite.
Rien ne part avant « Les envois commencent le » (02/01/2027 par défaut, comme les autres envois automatiques).
BARÈME PROPRE (07/12/2026, sa question « palier presque atteint, ça s'envoie aussi avec seuil ? ») : un client qui a un
barème de ristourne À LUI (page Ristournes) reçoit le message « Palier de ristourne » même s'il n'est pas dans les
groupes relancés (ex. STE TAURUS, groupe « Autres », 5 % sur tout dès 50 000 DT) — celui-là seulement, jamais les
trois autres. Le chiffre d'affaires de déclenchement d'un barème est un palier comme un autre.
⛔ DEV : ni SMS, ni e-mail, ni appel au site — tout est simulé.

Chaque message laisse une ligne « Relance Pro » (journal + bilan : a-t-il été livré de nouveau ensuite ?) montrée sur la
ligne du client dans « Clients Pro ». RÉGLAGE : « Config Relances Pros », modifié depuis l'écran « Clients Pro »
(bouton « Régler », direction seulement) ; les textes des SMS sont avec les autres, dans « Config Modeles SMS ».

Cet écran montre aussi les DEMANDES REÇUES DU SITE (demandes_site) : « Devenir client pro » (pistes) et candidatures de
techniciens partenaires — `demandes()`.

`situation`, `a_envoyer`, `texte_offre` et `texte_sms` sont PURES.
"""
from __future__ import annotations

import frappe
from frappe.utils import add_days, add_months, cint, flt, formatdate, get_datetime, getdate, now_datetime, nowdate

DOCTYPE = "Relance Pro"
CONFIG = "Config Relances Pros"
PALIER, BIENVENUE, PERDU, RETARD = "Palier de ristourne", "Jamais acheté", "Perdu", "En retard"
TYPES = (PALIER, BIENVENUE, PERDU, RETARD)             # dans l'ordre de priorité
MODELES = {PALIER: "pro_palier", BIENVENUE: "pro_bienvenue", PERDU: "pro_perdu", RETARD: "pro_retard"}
ACTIFS = {PALIER: "palier_actif", BIENVENUE: "bienvenue_actif", PERDU: "perdu_actif", RETARD: "retard_actif"}
POURCENTS = {BIENVENUE: "bienvenue_pourcent", PERDU: "perdu_pourcent"}
ORIGINE = "Relance pro automatique"                    # champ « Liste d'appel » du bon de réduction
MOTIF_BON = "Campagne"
BADGES_SANS_RELANCE = ("Attention impayé", "Mauvais payeur")   # = badges_client.IMPAYE, MAUVAIS
MOTIFS = ("recent", "deja_dit", "paiement", "refus_sms", "sans_mobile", "bon_en_cours", "eteint")
ECHECS_DE_SUITE = 3
JOURS_SUIVI = 90                                       # une relance « compte » si le client est livré dans les 90 jours

DEFAUTS = {
    "actif": 1, "date_debut": "2027-01-02", "jours_entre_messages": 30, "max_par_jour": 20,
    "groupes": "Technicien\nQuincaillerie\nCompte Pro\nPro Grand Rayon", "lien_fiche": "",
    "retard_actif": 1, "retard_jours_min": 30, "palier_actif": 1, "palier_part": 25.0,
    "bienvenue_actif": 1, "bienvenue_pourcent": 5.0, "perdu_actif": 1, "perdu_pourcent": 5.0,
    "code_validite_jours": 30, "redite_mois": 6,
}
TEXTES = ("date_debut", "groupes", "lien_fiche")       # les réglages qui ne sont pas des nombres


def log(msg):
    from customization_app import relances_config as RC

    RC.journal("maintenance_sms").info(msg)


def reglages() -> dict:
    """Le réglage en vigueur, défauts compris (un réglage vide retombe sur son défaut) ; ne lève jamais."""
    out = dict(DEFAUTS)
    try:
        for champ, valeur in frappe.db.sql("select field, value from tabSingles where doctype = %s", (CONFIG,)):
            if champ in DEFAUTS and valeur not in (None, ""):
                out[champ] = valeur if champ in TEXTES else flt(valeur)
    except Exception:
        pass
    from customization_app import clients_b2b as C

    out["groupes_liste"] = [g for g in (x.strip() for x in str(out["groupes"]).split("\n")) if g in C.GROUPES_B2B]
    return out


def poser_defauts() -> list:
    """Écrit en base les réglages qui n'y sont pas encore (jamais ceux qui y sont) : sans cela la fiche « Config
    Relances Pros » afficherait des 0, et son premier « Enregistrer » ferait de ces 0 la règle. → les champs posés."""
    presents = {r[0] for r in frappe.db.sql("select field from tabSingles where doctype = %s", (CONFIG,))}
    champs = {f.fieldname for f in frappe.get_meta(CONFIG).fields}
    poses = []
    for champ, valeur in DEFAUTS.items():
        if champ in champs and champ not in presents and valeur != "":
            frappe.db.set_single_value(CONFIG, champ, valeur, update_modified=False)
            poses.append(champ)
    return poses


def pas_commence(cfg: dict, today) -> str | None:
    debut = cfg.get("date_debut")
    if debut and getdate(today) < getdate(debut):
        return "Les envois commencent le %s." % formatdate(debut, "dd/MM/yyyy")
    return None


# ── Règles pures ─────────────────────────────────────────────────────────────

def _nombre(v) -> str:
    return ("%.3f" % flt(v)).rstrip("0").rstrip(".").replace(".", ",")


def situation(l: dict, cfg: dict) -> tuple[str | None, dict]:
    """(le message que la situation du client appelle, ses précisions) — ou (None, {}) s'il n'y a rien à lui dire. PURE.
    `l` : une ligne de clients_b2b._charger (12 derniers mois). Un seul message, dans l'ordre de TYPES."""
    alertes = l.get("alertes") or []
    prochain = (((l.get("ristourne") or {}).get("palier")) or {}).get("prochain") or {}
    manque, seuil = flt(prochain.get("manque")), flt(prochain.get("seuil"))
    if (cint(cfg.get("palier_actif")) and seuil > 0 and flt(l.get("ca_ht_annee")) > 0
            and 0 < manque <= seuil * flt(cfg.get("palier_part")) / 100.0):
        fin = prochain.get("fin")
        gain = flt(prochain.get("gain"))                # barème « sur tout le montant » : ce qu'il aura gagné au seuil
        return PALIER, {"manque": manque, "taux": flt(prochain.get("taux")), "seuil": seuil, "fin": fin, "gain": gain,
                        "cle": "%s:%s" % (str(fin or "")[:4], _nombre(seuil)),
                        "detail": "Il manque %s DT pour le palier à %s %%%s" % (
                            _nombre(round(manque)), _nombre(prochain.get("taux")),
                            (" (il aura alors %s DT de ristourne)" % _nombre(round(gain))) if gain > 0 else "")}
    if not l.get("a_deja_achete"):
        return (BIENVENUE, {"detail": "N’a jamais acheté"}) if cint(cfg.get("bienvenue_actif")) else (None, {})
    if "perdu" in alertes:
        return (PERDU, {"detail": "Rien depuis 12 mois"}) if cint(cfg.get("perdu_actif")) else (None, {})
    if "retard" in alertes and cint(cfg.get("retard_actif")):
        jours = cint(l.get("jours_depuis_bl"))
        # Un client qui achète tous les 5 jours est « en retard » au 8e : c'est l'affaire du commercial, pas d'un SMS.
        if jours < cint(cfg.get("retard_jours_min")):
            return None, {}
        return RETARD, {"jours": jours, "detail": "%d jours sans livraison%s" % (
            jours, (" (rythme : %s j)" % _nombre(l["rythme"])) if l.get("rythme") else "")}
    return None, {}


def a_envoyer(type_: str, l: dict, precisions: dict, passees: list, today, cfg: dict) -> str | None:
    """None si le message peut partir, sinon pourquoi il ne part pas (un des MOTIFS). PURE.
    `passees` : les relances déjà envoyées à ce client, [{type, envoye_le, cle}]."""
    today = getdate(today)
    if l.get("badge_paiement") in BADGES_SANS_RELANCE:
        return "paiement"
    if l.get("refus_sms"):
        return "refus_sms"
    if not l.get("numero"):
        return "sans_mobile"
    jours = cint(cfg.get("jours_entre_messages"))
    if any((today - getdate(p["envoye_le"])).days < jours for p in passees):
        return "recent"
    memes = [p for p in passees if p["type"] == type_]
    if type_ == RETARD:
        # Une fois par silence : le suivant attend une nouvelle livraison.
        dernier_bl = getdate(l["derniere_bl"]) if l.get("derniere_bl") else None
        if any(not dernier_bl or getdate(p["envoye_le"]) >= dernier_bl for p in memes):
            return "deja_dit"
    elif type_ == PALIER:
        if any((p.get("cle") or "") == precisions.get("cle") for p in memes):
            return "deja_dit"
    else:
        limite = add_months(today, -max(cint(cfg.get("redite_mois")), 1))
        if any(getdate(p["envoye_le"]) > getdate(limite) for p in memes):
            return "deja_dit"
        if flt(cfg.get(POURCENTS[type_])) > 0 and l.get("bon_en_cours"):
            return "bon_en_cours"
    return None


def texte_offre(T: dict, pourcent: float, code: str, fin) -> str:
    """La phrase du code de réduction glissée dans un message ; vide sans code (réglage à 0). PURE."""
    from customization_app.modeles_sms import rendre

    if flt(pourcent) <= 0 or not code:
        return ""
    return rendre(T["pro_offre"], {"pourcent": _nombre(pourcent), "code": code, "date": formatdate(fin, "dd/MM/yyyy")})


def texte_sms(T: dict, type_: str, nom_client: str, precisions: dict, lien: str, contact: str = "", offre: str = "") -> str:
    """Le SMS d'une relance. Les lignes restées vides (pas de contact, pas d'offre) sont retirées. PURE."""
    from customization_app.modeles_sms import rendre

    texte = rendre(T[MODELES[type_]], {
        "nom_client": " ".join(str(nom_client or "").split()), "lien_fiche": lien or "", "contact": contact or "",
        "offre": offre or "", "jours": str(cint(precisions.get("jours"))), "manque": _nombre(round(flt(precisions.get("manque")))),
        "taux": _nombre(precisions.get("taux")), "date": formatdate(precisions["fin"], "dd/MM/yyyy") if precisions.get("fin") else "",
        "gain": _nombre(round(flt(precisions.get("gain")))) if flt(precisions.get("gain")) > 0 else "",
        "signature": T.get("signature", "")})
    return "\n".join(ligne.rstrip() for ligne in texte.split("\n") if ligne.strip())


# ── Lecture ──────────────────────────────────────────────────────────────────

def simulation() -> bool:
    from customization_app import bons_email

    return bons_email.simulation()


def lien_fiche(cfg: dict) -> str:
    lien = str(cfg.get("lien_fiche") or "").strip()
    if lien:
        return lien
    from customization_app.frais_livraison import url_publique

    return url_publique("/client_login")


def contact() -> str:
    """« Jamel 20 123 456 » : le responsable technico-commercial (demandes_site), ou rien."""
    try:
        from customization_app import demandes_site as D

        r = D.responsable()
        if r and r.get("telephone"):
            return "%s %s" % ((r.get("nom") or "").split(" ")[0], r["telephone"])
    except Exception:
        pass
    return ""


def dernieres_par_client(clients: list | None = None) -> dict:
    """{client: [{type, envoye_le, cle, name}]} — les relances déjà envoyées, la plus récente d'abord."""
    filtres = {"client": ["in", clients]} if clients else {}
    out = {}
    for r in frappe.get_all(DOCTYPE, filters=filtres, fields=["name", "client", "type", "envoye_le", "cle", "detail",
                                                              "a_commande_le"],
                            order_by="envoye_le desc", limit_page_length=0):
        out.setdefault(r.client, []).append(r)
    return out


def baremes_propres_hors_groupes(groupes: list, today) -> list:
    """Les lignes « Clients Pro » des clients qui ont un barème de ristourne à eux SANS être dans les groupes relancés.
    Ils ne sont concernés que par le message « Palier de ristourne » (candidats)."""
    from customization_app import clients_b2b as C

    propres = list(C._paliers_par_client(today))
    if not propres:
        return []
    lignes = []
    for f in frappe.get_all("Customer", filters={"name": ["in", propres], "disabled": 0, "customer_group": ["not in", list(groupes)]},
                            fields=["name", "customer_group"], limit_page_length=0):
        lignes += C._charger([f.customer_group], periode="12m", client=f.name, aujourd_hui=today)["lignes"]
    return lignes


def candidats(today=None, cfg: dict | None = None) -> tuple[list, dict]:
    """(les clients à relancer aujourd'hui, le compte des écartés). Chaque client : la ligne de « Clients Pro », plus
    `type`, `precisions`, `numero`. Les plus gros clients d'abord ; au plus `max_par_jour`."""
    from customization_app import bons_reduction as B
    from customization_app import clients_b2b as C
    from customization_app import relances_config as RC
    from customization_app.Maintenance.relance_maintenance_sms import traiter_numero_tel

    today = getdate(today or nowdate())
    cfg = cfg or reglages()
    ecartes = {m: 0 for m in MOTIFS}
    ecartes["en_attente"] = 0
    if not cfg["groupes_liste"]:
        return [], ecartes
    lignes = C._charger(cfg["groupes_liste"], periode="12m", aujourd_hui=today)["lignes"]
    hors_groupes = baremes_propres_hors_groupes(cfg["groupes_liste"], today) if cint(cfg.get("palier_actif")) else []
    palier_seulement = {l["client"] for l in hors_groupes}       # hors des groupes relancés : le palier, rien d'autre
    lignes = lignes + hors_groupes
    noms = [l["client"] for l in lignes]
    fiches = {f.name: f for f in frappe.get_all("Customer", filters={"name": ["in", noms]},
                                                fields=["name", "custom_liste_telephone", "mobile_no"], limit_page_length=0)}
    refus = RC.clients_refus_sms()
    passees = dernieres_par_client(noms)
    en_cours = set(frappe.get_all(B.DOCTYPE, filters={"client": ["in", noms], "statut": B.EMIS, "valable_jusquau": [">=", today]},
                                  pluck="client"))
    retenus = []
    for l in lignes:
        type_, precisions = situation(l, cfg)
        if not type_ or (l["client"] in palier_seulement and type_ != PALIER):
            continue
        f = fiches.get(l["client"]) or {}
        numeros = traiter_numero_tel(f.get("custom_liste_telephone") or "") or traiter_numero_tel(f.get("mobile_no") or "") or []
        l = dict(l, numero=numeros[0] if numeros else "", refus_sms=l["client"] in refus, bon_en_cours=l["client"] in en_cours,
                 badge_paiement=(l.get("badge_paiement") or {}).get("badge") or "")
        refus_ = a_envoyer(type_, l, precisions, passees.get(l["client"], []), today, cfg)
        if refus_:
            ecartes[refus_] += 1
            continue
        retenus.append(dict(l, type=type_, precisions=precisions))
    retenus.sort(key=lambda c: (-flt(c.get("ca_ht")), c.get("nom") or ""))
    limite = max(cint(cfg.get("max_par_jour")), 0)
    ecartes["en_attente"] = max(len(retenus) - limite, 0)
    return retenus[:limite], ecartes


# ── Envoi ────────────────────────────────────────────────────────────────────

def _contenu_email(type_: str, nom: str, precisions: dict, lien: str, contact_: str, bon=None) -> tuple[str, str]:
    """(sujet, page) de l'e-mail qui double le SMS."""
    from frappe.utils import escape_html

    from customization_app import bons_email
    from customization_app import bons_reduction as B

    nom = escape_html(" ".join(str(nom or "").split()))
    titres = {PALIER: "Vous êtes tout près du palier de ristourne suivant",
              BIENVENUE: "Votre espace pro Aqua World est ouvert",
              PERDU: "Vos prix pros vous attendent",
              RETARD: "Besoin de réapprovisionner ?"}
    corps = {
        PALIER: "Il vous manque <b>%s DT HT</b> d’achats%s pour passer à <b>%s %% de ristourne</b>.%s" % (
            _nombre(round(flt(precisions.get("manque")))),
            (" avant le %s" % formatdate(precisions["fin"], "dd/MM/yyyy")) if precisions.get("fin") else "",
            _nombre(precisions.get("taux")),
            (" Vous aurez alors <b>%s DT de ristourne</b> sur tous vos achats de l’année." % _nombre(round(flt(precisions.get("gain")))))
            if flt(precisions.get("gain")) > 0 else ""),
        BIENVENUE: "Votre compte pro est ouvert : vos prix, votre liste de prix et votre ristourne sont dans votre espace pro.",
        PERDU: "Cela fait longtemps que nous ne vous avons pas livré. Vos prix pros et votre liste de prix sont toujours dans votre espace pro.",
        RETARD: "Cela fait <b>%d jours</b> sans commande. Vos prix pros et votre liste de prix sont dans votre espace pro." % cint(precisions.get("jours")),
    }
    carte = ""
    if bon:
        carte = ('<div style="margin:0 0 16px;padding:14px 16px;border:2px dashed #16a34a;border-radius:10px;background:#f0fdf4">'
                 '<div style="font-size:13px;color:#166534">Votre code</div>'
                 '<div style="font-size:22px;font-weight:700;letter-spacing:1px;color:#14532d">%s</div>'
                 '<div style="margin-top:4px"><b>%s %% sur votre prochaine commande</b>, hors installation</div>'
                 '<div style="font-size:13px;color:#166534">Valable jusqu’au %s, une seule fois</div></div>' % (
                     escape_html(bon.name), _nombre(bon.montant), formatdate(bon.valable_jusquau, "dd/MM/yyyy")))
    bouton = ('<p style="margin:0 0 14px"><a href="%s" style="display:inline-block;padding:10px 18px;border-radius:8px;'
              'background:#0f4c81;color:#ffffff;text-decoration:none;font-weight:700">Ouvrir mon espace pro</a></p>'
              % escape_html(lien)) if lien else ""
    page = bons_email._page(titres[type_], ["Bonjour %s," % nom, corps[type_]], carte, bouton, "Aqua World",
                            ("Votre contact : %s" % contact_) if contact_ else "")
    return "Aqua World — " + titres[type_][0].lower() + titres[type_][1:], page


def _creer_bon(c: dict, cfg: dict, today):
    """Le code de réduction d'un message « Jamais acheté » / « Perdu » (None si le réglage est à 0)."""
    from customization_app import bons_reduction as B
    from customization_app import offre_site as OS

    pourcent = flt(cfg.get(POURCENTS.get(c["type"], ""), 0)) if c["type"] in POURCENTS else 0
    if pourcent <= 0:
        return None
    doc = OS._creer_bon({"client": c["client"]}, B.reglages(), today, motif=MOTIF_BON, origine=ORIGINE, pourcent=pourcent,
                        jours=cint(cfg.get("code_validite_jours")) or 30,
                        note="Relance automatique des pros : %s." % c["precisions"].get("detail", c["type"]), pros=True)
    OS.creer_code_sur_le_site(doc, dict(B.reglages(), offre_site_panier_max=0))      # lève : sans code sur le site, pas de message
    return doc


def envoyer(dry_run: bool = False, today=None) -> dict:
    """Le passage du jour. `dry_run` : rien n'est écrit, créé ni envoyé ; on rend les SMS tels qu'ils partiraient."""
    from customization_app import bons_email, modeles_sms
    from customization_app import bons_reduction as B
    from customization_app.customize_erpnext.doctype.compagne_sms.compagne_sms import envoyer_sms_verifie

    today = getdate(today or nowdate())
    cfg = reglages()
    choisis, ecartes = candidats(today, cfg)
    T = modeles_sms.textes()
    lien, contact_ = lien_fiche(cfg), contact()
    simule = simulation()
    resume = {"candidats": len(choisis), "envoyes": 0, "emails": 0, "echecs": 0, "simules": simule, "ecartes": ecartes,
              "par_type": {t: sum(1 for c in choisis if c["type"] == t) for t in TYPES}}
    if dry_run:
        fin = add_days(today, cint(cfg.get("code_validite_jours")) or 30)
        resume["apercu"] = [{
            "client": c["client"], "nom": c["nom"], "groupe": c["groupe"], "type": c["type"], "detail": c["precisions"].get("detail"),
            "sms": texte_sms(T, c["type"], c["nom"], c["precisions"], lien, contact_,
                             texte_offre(T, flt(cfg.get(POURCENTS.get(c["type"], ""), 0)) if c["type"] in POURCENTS else 0, "AWXXXXX", fin)),
        } for c in choisis]
        return resume
    de_suite = 0
    for c in choisis:
        frappe.db.savepoint("relance_pro")
        try:
            bon = _creer_bon(c, cfg, today)
            sms = texte_sms(T, c["type"], c["nom"], c["precisions"], lien, contact_,
                            texte_offre(T, bon.montant, bon.name, bon.valable_jusquau) if bon else "")
            if simule:
                etat = "simulé (dev) vers %s" % c["numero"]
            else:
                envoyer_sms_verifie(c["numero"], sms, tentatives=2)
                etat = "envoyé au %s" % c["numero"]
            sujet, page = _contenu_email(c["type"], c["nom"], c["precisions"], lien, contact_, bon)
            courriel = bons_email.envoyer(c["client"], sujet, page)
            ligne = frappe.get_doc({"doctype": DOCTYPE, "client": c["client"], "groupe": c["groupe"], "type": c["type"],
                                    "envoye_le": now_datetime(), "detail": c["precisions"].get("detail"),
                                    "cle": c["precisions"].get("cle"), "numero": c["numero"], "sms_etat": etat,
                                    "email_etat": courriel["etat"], "sms_texte": sms, "bon": bon.name if bon else None})
            ligne.insert(ignore_permissions=True)
            if bon:
                frappe.db.set_value(B.DOCTYPE, bon.name, {"sms_texte": sms, "sms_envoye_le": now_datetime()})
                bons_email.noter_sur_le_bon(bon.name, courriel)
            B._trace_client(c["client"], "📩 Relance automatique des pros « %s » (%s)%s. SMS : %s. E-mail : %s." % (
                c["type"], c["precisions"].get("detail") or "", (" avec le code %s" % bon.name) if bon else "", etat, courriel["etat"]))
            frappe.db.commit()
            resume["envoyes"] += 1
            resume["emails"] += 1 if bons_email.parti(courriel) else 0
            de_suite = 0
        except Exception:
            resume["echecs"] += 1
            frappe.db.rollback(save_point="relance_pro")
            frappe.log_error(title="Relance pro — %s" % c["client"], message=frappe.get_traceback())
            de_suite += 1
            if de_suite >= ECHECS_DE_SUITE:
                resume["arret"] = True
                log("[Relances pros] passage arrêté après %d échecs de suite" % de_suite)
                break
    log("[Relances pros] %d messages (%d e-mails), %d échecs, %d en attente de la limite du jour, par message : %s" % (
        resume["envoyes"], resume["emails"], resume["echecs"], ecartes.get("en_attente", 0), resume["par_type"]))
    return resume


def suivre(today=None) -> int:
    """Le client relancé a-t-il été livré ensuite ? Note la première livraison validée après le message (90 jours)."""
    today = getdate(today or nowdate())
    n = 0
    for r in frappe.get_all(DOCTYPE, filters={"a_commande_le": ["is", "not set"], "envoye_le": [">=", add_days(today, -JOURS_SUIVI)]},
                            fields=["name", "client", "envoye_le"], limit_page_length=0):
        bl = frappe.get_all("Delivery Note", filters={"customer": r.client, "docstatus": 1, "is_return": 0,
                                                      "posting_date": [">=", getdate(r.envoye_le)],
                                                      "creation": [">", r.envoye_le]},
                            fields=["name", "posting_date"], order_by="posting_date asc, creation asc", limit=1)
        if bl:
            frappe.db.set_value(DOCTYPE, r.name, {"a_commande_le": bl[0].posting_date, "livraison": bl[0].name}, update_modified=False)
            n += 1
    return n


def passage_du_matin():
    cfg = reglages()
    suivis = suivre()                                   # même éteintes : les relances déjà parties sont suivies
    frappe.db.commit()
    if not cint(cfg.get("actif")):
        return {"actif": False, "suivis": suivis}
    attente = pas_commence(cfg, nowdate())
    if attente:
        return {"actif": True, "attente": attente, "suivis": suivis}
    return dict(envoyer(), suivis=suivis)


# ── Écran « Clients Pro » ────────────────────────────────────────────────────

def _guard():
    from customization_app import clients_b2b as C

    frappe.only_for(C.ROLES)


def _direction() -> bool:
    return frappe.session.user == "Administrator" or "System Manager" in frappe.get_roles()


def bilan() -> list:
    """Par message : combien envoyés, combien de clients livrés de nouveau ensuite."""
    out = []
    for t in TYPES:
        envoyes = frappe.db.count(DOCTYPE, {"type": t})
        if envoyes:
            out.append({"type": t, "envoyes": envoyes,
                        "livres": frappe.db.count(DOCTYPE, {"type": t, "a_commande_le": ["is", "set"]})})
    return out


@frappe.whitelist()
def etat():
    """Pour l'écran « Clients Pro » : en marche ou non, le réglage, qui recevrait quoi au prochain passage, le bilan."""
    _guard()
    cfg = reglages()
    r = envoyer(dry_run=True)
    return {"actif": bool(cint(cfg.get("actif"))), "attente": pas_commence(cfg, nowdate()), "peut_regler": _direction(),
            "reglage": {k: cfg[k] for k in DEFAUTS}, "groupes": cfg["groupes_liste"],
            "candidats": r["candidats"], "par_type": r["par_type"], "ecartes": r["ecartes"], "simules": r["simules"],
            "exemples": r["apercu"], "bilan": bilan(), "lien": lien_fiche(cfg), "contact": contact()}


@frappe.whitelist(methods=["POST"])
def regler(valeurs):
    """Enregistre le réglage depuis l'écran « Clients Pro » (direction seulement)."""
    if not _direction():
        frappe.throw("Seule la direction peut modifier le réglage des relances des pros.", frappe.PermissionError)
    from customization_app import clients_b2b as C

    if isinstance(valeurs, str):
        valeurs = frappe.parse_json(valeurs)
    doc = frappe.get_single(CONFIG)
    for champ in DEFAUTS:
        if champ not in valeurs:
            continue
        v = valeurs[champ]
        if champ == "groupes":
            if isinstance(v, (list, tuple)):
                v = "\n".join(v)
            v = "\n".join(g for g in (x.strip() for x in str(v or "").split("\n")) if g in C.GROUPES_B2B)
        elif champ == "date_debut":
            v = str(getdate(v)) if v else DEFAUTS["date_debut"]
        elif champ == "lien_fiche":
            v = str(v or "").strip()[:140]
        elif champ.endswith("_actif") or champ == "actif":
            v = 1 if cint(v) else 0
        elif champ in ("bienvenue_pourcent", "perdu_pourcent"):
            v = min(max(flt(v), 0), 50)
        elif champ == "palier_part":
            v = min(max(flt(v), 1), 100)
        else:
            v = max(cint(v), 0 if champ == "max_par_jour" else 1)
        doc.set(champ, v)
    doc.save(ignore_permissions=True)
    # Un nombre à 0 doit rester 0 (« sans code », « 0 message par jour ») : le défaut ne revient que sur un champ vide.
    return etat()


@frappe.whitelist()
def demandes(jours: int = 90):
    """Les demandes reçues du site (demandes_site) : « Devenir client pro » (pistes de source « Site web ») et
    candidatures de techniciens partenaires. Chaque demande dit si son numéro est déjà celui d'un client."""
    _guard()
    from customization_app import demandes_site as D

    depuis = add_days(nowdate(), -max(cint(jours), 1))
    out = []
    for l in frappe.get_all("Lead", filters={"source": D.SOURCE_LEAD, "creation": [">=", depuis]},
                            fields=["name", "first_name", "company_name", "mobile_no", "state", "city", "status", "creation", "lead_owner"],
                            order_by="creation desc", limit_page_length=200):
        out.append({"genre": "Client pro", "doctype": "Lead", "nom": l.name, "qui": l.company_name or l.first_name,
                    "contact": l.first_name if l.company_name else "", "telephone": l.mobile_no,
                    "lieu": ", ".join(x for x in (l.city, l.state) if x), "statut": l.status, "recu_le": l.creation,
                    "nouvelle": l.status in ("Lead", "Open")})
    if frappe.db.exists("DocType", D.DOCTYPE_CANDIDATURE):
        for c in frappe.get_all(D.DOCTYPE_CANDIDATURE, filters={"creation": [">=", depuis]},
                                fields=["name", "nom", "telephone", "gouvernorat", "villes", "metier", "statut", "creation",
                                        "aussi_client_pro"], order_by="creation desc", limit_page_length=200):
            out.append({"genre": "Technicien partenaire", "doctype": D.DOCTYPE_CANDIDATURE, "nom": c.name, "qui": c.nom,
                        "contact": c.metier or "", "telephone": c.telephone,
                        "lieu": ", ".join(x for x in (c.villes, c.gouvernorat) if x), "statut": c.statut, "recu_le": c.creation,
                        "nouvelle": c.statut == "Nouvelle", "aussi_client_pro": bool(c.aussi_client_pro)})
    for d in out:
        d["jours"] = (getdate(nowdate()) - getdate(d["recu_le"])).days
        d["recu_le"] = str(d["recu_le"])[:16]
        client = D._client_existant(d["telephone"]) if d.get("telephone") else None
        if client:
            d["client"] = client
            d["client_groupe"] = frappe.db.get_value("Customer", client, "customer_group")
    out.sort(key=lambda d: (0 if d["nouvelle"] else 1, -getdate(d["recu_le"][:10]).toordinal()))
    return {"demandes": out, "nouvelles": sum(1 for d in out if d["nouvelle"]), "jours": cint(jours)}


@frappe.whitelist(methods=["POST"])
def demande_appelee(doctype: str, nom: str):
    """« ✅ Appelé » : la demande n'est plus nouvelle (piste « Replied », candidature « Appelé »)."""
    _guard()
    from customization_app import demandes_site as D

    if doctype == "Lead":
        if frappe.db.get_value("Lead", nom, "source") != D.SOURCE_LEAD:
            frappe.throw("Cette piste ne vient pas du site.")
        frappe.db.set_value("Lead", nom, "status", "Replied")
    elif doctype == D.DOCTYPE_CANDIDATURE:
        frappe.db.set_value(D.DOCTYPE_CANDIDATURE, nom, "statut", "Appelé")
    else:
        frappe.throw("Demande inconnue.")
    frappe.get_doc(doctype, nom).add_comment("Comment", "✅ Appelé (noté depuis l’écran « Clients Pro »).")
    return demandes()
