"""Offre du site pour les clients HORS SECTEUR (05/12/2026) — un code de réduction à saisir sur le site internet.

SA DEMANDE : « pour les clients hors secteur qui n'ont pas acheté chez nous, ce sera bien de les relancer avec des offres
d'achat sur le site » ; ses décisions : « une offre de 10 % sur son futur achat, valable 30 jours », par SMS et e-mail,
pour TOUS les clients concernés (pas de tirage au sort).

Chez eux, pas de technicien : à l'échéance de leurs filtres ils reçoivent déjà les SMS 1 et 2 « Commandez vos filtres sur
notre site », sans offre, puis plus rien. Ce module est le pendant du 3e SMS du Grand Tunis (relance_bon) : 14 jours
après le SMS 2, s'ils n'ont rien commandé, un dernier message porte un code de réduction.

LE CODE est un « Bon de reduction » de type « Pourcentage sur le site » (motif « Offre du site ») : ERPNext le crée,
le pose sur le site par l'API WooCommerce (coupon en pourcentage, une seule utilisation, date de fin), et le suit —
chaque matin il relit les commandes du site de ces clients et marque le code « Utilisé » avec la commande et la remise.
Il ne se pose jamais TOUT SEUL sur une commande saisie dans ERPNext ; le client qui commande par téléphone peut le
donner : tapé dans « Bon de réduction » de la commande, il retire son pourcentage de toutes les lignes sauf
l'installation (bons_reduction._appliquer_code_site ; sa décision : « les 10 % ne touchent pas l'installation, partout »), et la validation le supprime du site (`retirer_du_site`) — une annulation l'y remet.

QUI N'EN REÇOIT PAS : pro, client géré par le partenaire ou dans le gouvernorat d'un partenaire (lui se déplace),
« À requalifier » / « Perdu », refus des SMS, client qui a commandé ou été livré depuis le SMS 2, sans mobile, client qui
doit de l'argent ou « à surveiller », bon déjà en cours, offre du site déjà reçue depuis un an.

Rien ne part avant le jour réglé (« Les envois automatiques commencent le »). Réglages : « Config Bons Reduction »,
section « Offre du site ». Passage : chaque matin avec le 3e SMS (relance_bon.run_cron).
⛔ DEV : ni SMS, ni e-mail, ni appel au site — tout est simulé (le dev ne vise jamais la vraie boutique).

ESSAYÉ SUR LE SITE D'ESSAI le 05/12/2026 (coupon awessai1, commande 8629 passée par la session du site) : article
1,700 → 1,530, livraison 10,000 → 9,000, 2e utilisation refusée ; ERPNext y relit 1,170 de remise. Côté site : la règle
de livraison est le mu-plugin aqua-delivery/coupons.php (elle ne réduit pas l'installation), le champ « code promo »
n'existe que dans le PANIER, le code s'ajoute aux promotions et aux prix par paliers, et les seuils de livraison se
calculent sur le panier après remise.

CAMPAGNE « JAMAIS COMMANDÉ » (05/12/2026, plus bas) : le même code, à 5 %, pour la prochaine commande de tout client non
pro qui n'a jamais commandé — lancée à la main depuis la page « Bilan des bons », N clients par jour.

`charge_du_code`, `texte_sms`, `code_utilise_dans`, `texte_sms_campagne` et `trier_campagne` sont PURES.
"""
from __future__ import annotations

from customization_app.Maintenance import contacts
import frappe
from frappe.utils import add_days, cint, flt, formatdate, getdate, now_datetime, nowdate

from customization_app import bons_reduction as B
from customization_app import relance_bon as RB
from customization_app import relances_config as RC

ORIGINE = "Offre du site automatique"       # champ « Liste d'appel » du bon : d'où il vient
JOURS_SANS_REDITE = 365
JOURS_SUIVI = 3                             # commandes du site relues sur 3 jours (le dimanche n'a pas de passage)
ECHECS_DE_SUITE = 3                         # un passage s'arrête après 3 envois ratés d'affilée (panne, crédit SMS épuisé)
MOTIFS = ("pro", "hors_relance", "refus_sms", "zone_partenaire", "a_commande", "sans_mobile", "deja_offert",
          "bon_en_cours", "paiement")


def log(msg):
    RC.journal("maintenance_sms").info(msg)


# ── Fonctions pures ──────────────────────────────────────────────────────────

def _nombre(v) -> str:
    return ("%.3f" % flt(v)).rstrip("0").rstrip(".")


META_LIVRAISON = "aw_remise_livraison"       # sur le coupon : « oui » = le même pourcentage sur la livraison
META_REMISE_LIVRAISON = "aw_remise_livraison_montant"   # sur la commande du site : ce que le code a retiré de la livraison (TTC)


def charge_du_code(code: str, pourcent: float, fin, panier_max: float = 0, description: str = "") -> dict:
    """Le coupon WooCommerce du bon. PURE. Une seule utilisation, non cumulable. WooCommerce arrête un code à 00:00 de sa
    date de fin : on lui donne le LENDEMAIN du dernier jour, pour que le dernier jour compte entier.
    « 10 % sur tout son panier, y compris la livraison s'il y en a » (sa décision du 05/12/2026) : un coupon WooCommerce
    ne touche pas la livraison de lui-même ; la marque META_LIVRAISON demande au site d'y retirer le même pourcentage
    (règle côté site, tenue par la session du site)."""
    charge = {"code": str(code).lower(), "discount_type": "percent", "amount": _nombre(pourcent), "individual_use": True,
              "usage_limit": 1, "usage_limit_per_user": 1, "date_expires": "%sT00:00:00" % add_days(getdate(fin), 1),
              "description": description or "Offre du site ERPNext",
              "meta_data": [{"key": META_LIVRAISON, "value": "oui"}]}
    if flt(panier_max) > 0:
        charge["maximum_amount"] = _nombre(panier_max)
    return charge


def texte_sms(T: dict, nom_client: str, pourcent: float, code: str, fin, lien_boutique: str) -> str:
    from customization_app.modeles_sms import rendre

    return rendre(T["offre_site"], {"nom_client": " ".join(str(nom_client or "").split()),
                                    "pourcent": _nombre(pourcent).replace(".", ","), "code": code,
                                    "date": formatdate(fin, "dd/MM/yyyy"), "lien_boutique": lien_boutique or "",
                                    "signature": T["signature"]})


def code_utilise_dans(commande_du_site: dict | None, code: str) -> float | None:
    """La remise (TTC) que ce code a faite sur cette commande du site, livraison comprise si le site l'a notée
    (META_REMISE_LIVRAISON) — None s'il n'y est pas. PURE."""
    for l in (commande_du_site or {}).get("coupon_lines") or []:
        if str(l.get("code") or "").lower() == str(code).lower():
            livraison = sum(flt(m.get("value")) for m in (commande_du_site.get("meta_data") or [])
                            if m.get("key") == META_REMISE_LIVRAISON)
            return round(flt(l.get("discount")) + flt(l.get("discount_tax")) + livraison, 3)
    return None


# ── Le site ──────────────────────────────────────────────────────────────────

def simulation() -> bool:
    from customization_app import bons_email

    return bons_email.simulation()


def _cible():
    """(adresse du site, (clé, secret)) de la boutique réglée dans « Regles Livraison » ; lève si elle n'est pas joignable."""
    from customization_app import frais_livraison as FL

    base, auth, refus = FL._cible(frappe.get_single(FL.REGLAGE))
    if refus:
        frappe.throw(refus)
    return base, auth


def _appel(methode: str, chemin: str, **k):
    import requests

    base, auth = _cible()
    rep = requests.request(methode, base + "/wp-json/wc/v3/" + chemin, auth=auth, timeout=30, **k)
    if not 200 <= rep.status_code < 300:
        frappe.throw("Site : %s %s" % (rep.status_code, rep.text[:300]))
    return rep.json()


def creer_code_sur_le_site(bon, cfg: dict) -> str:
    """Pose le code sur le site. Lève s'il n'y est pas : sans code sur le site, aucun message ne part."""
    if simulation():
        return "simulé (dev)"
    _appel("POST", "coupons", json=charge_du_code(bon.name, bon.montant, bon.valable_jusquau, cfg.get("offre_site_panier_max"),
                                                 "Offre du site ERPNext — %s" % (bon.nom_client or bon.client)))
    return "créé sur le site"


def retirer_du_site(bon: str):
    """Le code sert sur une commande saisie ICI (client au téléphone) : il est supprimé du site pour ne pas servir deux
    fois. LÈVE si le site dit qu'il a déjà servi là-bas. Si le site ne répond pas, la vente n'est pas bloquée : l'échec
    est journalisé et écrit sur la fiche client, à vérifier à la main. Dev : rien (aucun appel au site)."""
    if simulation():
        return "simulé (dev)"
    try:
        trouves = _appel("GET", "coupons", params={"code": bon.lower()})
    except Exception:
        frappe.log_error(title="Offre du site — code %s non retiré du site" % bon, message=frappe.get_traceback())
        B._trace_client(frappe.db.get_value(B.DOCTYPE, bon, "client"),
                        "⚠️ Code du site %s utilisé ici, mais le site n'a pas répondu : le code y est peut-être encore actif." % bon)
        return "site injoignable"
    if trouves and cint(trouves[0].get("usage_count")) > 0:
        frappe.throw("Le code %s a déjà servi sur le site : il ne peut pas être déduit une 2e fois. Retirez-le de la commande." % bon,
                     title="Bon de réduction")
    for c in trouves or []:
        try:
            _appel("DELETE", "coupons/%s" % c["id"], params={"force": "true"})
        except Exception:
            frappe.log_error(title="Offre du site — code %s non retiré du site" % bon, message=frappe.get_traceback())
            return "non retiré"
    return "retiré du site"


def remettre_sur_le_site(bon: str):
    """La commande saisie ici est annulée, le code redevient « Émis » : il est recréé sur le site (même code). Ne lève
    jamais : une annulation ne doit pas échouer pour cela."""
    try:
        doc = frappe.get_doc(B.DOCTYPE, bon)
        return creer_code_sur_le_site(doc, B.reglages())
    except Exception:
        frappe.log_error(title="Offre du site — code %s non remis sur le site" % bon, message=frappe.get_traceback())
        return "non remis"


# ── Lecture ──────────────────────────────────────────────────────────────────

def _ont_commande(clients: list, depuis) -> dict:
    """{client: date de sa dernière commande ou livraison depuis `depuis`} — commande du site ou saisie ici, brouillon compris."""
    if not clients:
        return {}
    out = {}
    for c, jour in frappe.db.sql(
            """SELECT customer, MAX(transaction_date) FROM `tabSales Order` WHERE docstatus < 2 AND customer IN %s
               AND transaction_date >= %s GROUP BY customer""", (tuple(clients), depuis)):
        out[c] = getdate(jour)
    for c, jour in frappe.db.sql(
            """SELECT customer, MAX(posting_date) FROM `tabDelivery Note` WHERE docstatus = 1 AND is_return = 0
               AND customer IN %s AND posting_date >= %s GROUP BY customer""", (tuple(clients), depuis)):
        out[c] = max(out.get(c, getdate(jour)), getdate(jour))
    return out


def candidats(today=None, cfg: dict | None = None) -> tuple[list, dict]:
    """(les clients à qui écrire aujourd'hui — les 2e SMS les plus récents d'abord, dans la limite du jour ; le compte
    des écartés par motif). Chaque candidat : {client, nom, numero, echeancier, sms2_le, gouvernorats}."""
    from customization_app import fiabilite_paiement as FP
    from customization_app import partenaire_clients as PC
    from customization_app.Maintenance.relance_maintenance_sms import traiter_numero_tel

    today = getdate(today or nowdate())
    cfg = cfg or B.reglages()
    rc = RC.config()
    du, au = RB.fenetre(today, cint(cfg["sms3_delai_jours"]) or 14, cint(cfg["sms3_age_max_jours"]) or 60)
    attente = RB.visites_en_attente(RB._visites(du, au), today, du, au)
    ecartes = {m: 0 for m in MOTIFS}
    par_client = {}
    for v in attente:                               # un client = sa visite au SMS 2 le plus récent
        c = par_client.setdefault(v["customer"], v)
        if getdate(v["custom_sms_2"]) > getdate(c["custom_sms_2"]):
            par_client[v["customer"]] = v
    fiches = RB._fiches(list(par_client))
    # Les clients dont TOUTES les adresses sont « Hors Secteur » (les autres relèvent du 3e SMS) — et, depuis le
    # 06/12/2026, ceux de nos secteurs au badge « Fait lui-même » : ils changent leurs cartouches seuls, on leur propose
    # donc leurs filtres, pas un technicien (réglage « Aussi aux clients qui font l'entretien eux-mêmes »).
    seuls = RB._font_eux_memes() if cint(cfg.get("offre_site_fait_seul")) else set()
    concernes = {c: v for c, v in par_client.items()
                 if fiches.get(c) and (c in seuls or ((fiches[c].secteurs or "").strip()
                                                      and not RB.dans_nos_secteurs(fiches[c].secteurs)))}
    if not concernes:
        return [], ecartes

    hors_relance = RC.clients_exclus_relance(rc)
    refus = RC.clients_refus_sms()
    zones = PC.zones_partenaires()
    commandes = _ont_commande(list(concernes), du)
    depuis = add_days(today, -JOURS_SANS_REDITE)
    deja = set(frappe.get_all(B.DOCTYPE, filters={"liste_appel": ORIGINE, "statut": ["!=", B.ANNULE], "creation": [">=", depuis],
                                                  "client": ["in", list(concernes)]}, pluck="client"))
    en_cours = set(frappe.get_all(B.DOCTYPE, filters={"statut": B.EMIS, "valable_jusquau": [">=", today],
                                                      "client": ["in", list(concernes)]}, pluck="client"))
    groupes_exclus = set(cfg["groupes_exclus_liste"]) | set(rc["groupes_b2b_liste"])

    retenus = []
    for client, v in concernes.items():
        f = fiches[client]
        gouvernorats = [g.strip() for g in str(f.gouvernorats or "").split("|") if g and g.strip()]
        numeros = traiter_numero_tel(f.telephones or "") or traiter_numero_tel(f.mobile_no or "")
        if (f.customer_group or "") in groupes_exclus:
            motif = "pro"
        elif client in hors_relance:
            motif = "hors_relance"
        elif client in refus:
            motif = "refus_sms"
        elif zones and PC.zone_partenaire(gouvernorats, zones):
            motif = "zone_partenaire"
        elif client in commandes and commandes[client] >= getdate(v["custom_sms_2"]):
            motif = "a_commande"
        elif not numeros:
            motif = "sans_mobile"
        elif client in deja:
            motif = "deja_offert"
        elif client in en_cours:
            motif = "bon_en_cours"
        else:
            motif = None
        if motif:
            ecartes[motif] += 1
            continue
        retenus.append({"client": client, "nom": f.customer_name or client, "numero": numeros[0], "echeancier": v["parent"],
                        "sms2_le": getdate(v["custom_sms_2"]), "gouvernorats": ", ".join(gouvernorats),
                        "fait_seul": client in seuls})

    retenus.sort(key=lambda r: (r["sms2_le"], r["client"]), reverse=True)
    limite = max(cint(cfg.get("offre_site_max_par_jour")), 0)
    choisis, en_attente = [], 0
    for r in retenus:
        if len(choisis) >= limite:
            en_attente += 1
            continue
        if FP.etat(r["client"], cfg)["niveau"] != FP.OK:      # le cron tourne en Administrator : il refuse lui-même
            ecartes["paiement"] += 1
            continue
        choisis.append(r)
    ecartes["en_attente"] = en_attente
    return choisis, ecartes


# ── Envoi ────────────────────────────────────────────────────────────────────

def _creer_bon(c: dict, cfg: dict, today, motif=None, origine=None, pourcent=None, jours=None, note=None, pros=False):
    doc = frappe.new_doc(B.DOCTYPE)
    doc.flags.pros_acceptes = bool(pros)             # relances_pro : un code pour un client pro
    doc.update({"client": c["client"], "motif": motif or B.MOTIF_SITE, "type_reduction": B.POURCENT_SITE,
                "montant": flt(pourcent) or flt(cfg.get("offre_site_pourcent")) or 10,
                "valable_jusquau": add_days(today, cint(jours) or cint(cfg.get("offre_site_validite_jours")) or 30),
                "liste_appel": origine or ORIGINE,
                "note": note or "Code du site : filtres dus, rien commandé depuis le 2e SMS du %s." % formatdate(c.get("sms2_le"), "dd/MM/yyyy")})
    doc.insert(ignore_permissions=True)
    return doc


def _envoyer_les_codes(choisis: list, cfg: dict, today, *, titre: str, texte, contenu_email, bon: dict, relance=False) -> dict:
    """Le cœur d'un envoi de codes du site : pour chaque client, le bon, le coupon sur le site, le SMS, l'e-mail, la
    trace. `texte(nom, pourcent, code, fin)` → le SMS ; `contenu_email(nom, reduction, fin, code)` → (sujet, page) ;
    `bon` : ce que `_creer_bon` reçoit en plus (motif, origine, pourcent, jours, note)."""
    from customization_app import bons_email
    from customization_app.customize_erpnext.doctype.compagne_sms.compagne_sms import envoyer_sms_verifie

    simule = simulation()
    resume = {"candidats": len(choisis), "codes": 0, "emails": 0, "echecs": 0, "simules": simule}
    de_suite = 0
    for c in choisis:
        frappe.db.savepoint("offre_site")
        try:
            if relance and not contacts.reserver(c["client"], today):
                continue
            doc = _creer_bon(c, cfg, today, **bon)
            creer_code_sur_le_site(doc, cfg)                 # lève : sans code sur le site, ni bon ni message
            sms = texte(c["nom"], doc.montant, doc.name, doc.valable_jusquau)
            if simule:
                etat = "simulé (dev) vers %s" % c["numero"]
            else:
                envoyer_sms_verifie(c["numero"], sms, tentatives=2)
                etat = "envoyé au %s" % c["numero"]
            sujet, page = contenu_email(c["nom"], B.texte_reduction(doc.type_reduction, doc.montant), doc.valable_jusquau, doc.name)
            courriel = bons_email.envoyer(c["client"], sujet, page)
            frappe.db.set_value(B.DOCTYPE, doc.name, {"sms_texte": sms, "sms_envoye_le": now_datetime()})
            bons_email.noter_sur_le_bon(doc.name, courriel)
            B._trace_client(c["client"], "🎁 Code du site %s offert (%s) : %s, valable jusqu'au %s. SMS : %s. E-mail : %s." % (
                doc.name, titre, B.texte_reduction(doc.type_reduction, doc.montant), formatdate(doc.valable_jusquau, "dd/MM/yyyy"),
                etat, courriel["etat"]))
            frappe.db.commit()                               # un code créé sur le site ne doit jamais perdre son bon
            resume["codes"] += 1
            resume["emails"] += 1 if bons_email.parti(courriel) else 0
            de_suite = 0
        except Exception:
            # Le code est peut-être déjà sur le site alors que le SMS n'est pas parti : sans bon ici il ne sert à
            # personne (le client ne le connaît pas), et le client sera repris au prochain passage avec un autre code.
            resume["echecs"] += 1
            frappe.db.rollback(save_point="offre_site")
            frappe.log_error(title="%s — %s" % (titre, c["client"]), message=frappe.get_traceback())
            de_suite += 1
            if de_suite >= ECHECS_DE_SUITE:
                # Site injoignable, passerelle SMS en panne ou crédit épuisé : insister créerait un code orphelin sur
                # le site par client. On s'arrête ; les clients non servis sont repris au passage suivant.
                resume["arret"] = True
                log("[%s] passage arrêté après %d échecs de suite" % (titre, de_suite))
                break
    return resume


def envoyer(dry_run: bool = False, today=None) -> dict:
    """Le passage du jour. `dry_run` : rien n'est écrit, créé ni envoyé ; on rend les SMS tels qu'ils partiraient."""
    from customization_app import bons_email, modeles_sms
    from customization_app.Maintenance.relance_maintenance_sms import get_relance_config

    today = getdate(today or nowdate())
    cfg = B.reglages()
    choisis, ecartes = candidats(today, cfg)
    choisis = contacts.disponibles(choisis, today)
    T = modeles_sms.textes()
    boutique, _phones = get_relance_config()
    pourcent = flt(cfg.get("offre_site_pourcent")) or 10
    if dry_run:
        fin = add_days(today, cint(cfg.get("offre_site_validite_jours")) or 30)
        apercu = [dict(c, sms2_le=str(c["sms2_le"]), sms=texte_sms(T, c["nom"], pourcent, "AWXXXXX", fin, boutique)) for c in choisis]
        resume = {"candidats": len(choisis), "codes": 0, "emails": 0, "echecs": 0, "simules": simulation()}
    else:
        resume = _envoyer_les_codes(
            choisis, cfg, today, relance=True, titre="Offre du site",
            texte=lambda nom, p, code, fin: texte_sms(T, nom, p, code, fin, boutique),
            contenu_email=lambda nom, reduction, fin, code: bons_email.contenu_offre_site(nom, reduction, fin, code, boutique,
                                                                                        signature=T["signature"]),
            bon={})
    resume["ecartes"] = ecartes
    log("[Offre du site] %s — %d codes (%d e-mails), %d échecs, %d en attente de la limite du jour, écartés : %s" % (
        "APERÇU" if dry_run else "passage", len(choisis) if dry_run else resume["codes"], resume["emails"], resume["echecs"],
        ecartes.get("en_attente", 0), {k: v for k, v in ecartes.items() if v and k in MOTIFS}))
    return dict(resume, apercu=apercu) if dry_run else resume


# ── Campagne : les clients qui n'ont jamais commandé ─────────────────────────
# SA DEMANDE (05/12/2026) : « pour tous les clients qui sont dans ma base de données, hors clients pros, techniciens,
# quincailleries, qui n'ont jamais commandé : envoie un code de réduction de 5 %, sur le site et applicable dans ERPNext,
# hors installation ». Une campagne, pas une règle permanente : elle se LANCE par un bouton (page « Bilan des bons »),
# vise les fiches qui existaient ce jour-là, sert chaque client UNE fois par lancement (et pas deux fois en moins de
# 6 mois, réglable : « je peux la lancer combien de fois par an ? » → deux), et s'écoule à raison de N clients par jour
# (passage du matin). Le code est le même objet que celui de l'offre hors secteur : sur le site (livraison comprise),
# ou tapé sur une commande saisie ici ; jamais sur l'installation.

ORIGINE_CAMPAGNE = "Campagne jamais commandé"
MOTIF_CAMPAGNE = "Campagne"
MOTIFS_CAMPAGNE = ("partenaire", "refus_sms", "sans_mobile", "numero_d_un_acheteur", "homonyme", "fiche_d_essai",
                   "numero_en_double", "deja_recu", "bon_en_cours")
# Doublons (son « oui » du 05/12/2026, après la mesure : ~25 fiches sur 1 409) : une fiche qui porte le numéro — mobile,
# fixe, adresse ou contact — ou le nom complet d'un client qui a DÉJÀ commandé n'est pas un nouveau client. Un numéro
# porté par 3 fiches ou plus est un contact collectif (ex. une association et ses membres) : il ne prouve rien.
NUMERO_COLLECTIF = 3


def nom_normalise(nom) -> str:
    """« Oueslati  Mohamed » = « mohamed OUESLATI » : sans accents, sans casse, mots triés. PURE."""
    import re
    import unicodedata

    s = unicodedata.normalize("NFKD", str(nom or "")).encode("ascii", "ignore").decode().lower()
    return " ".join(sorted(re.sub(r"[^a-z0-9 ]", " ", s).split()))


def nom_complet(nom) -> bool:
    """Assez long pour qu'un même nom désigne la même personne : deux mots au moins, 8 lettres au moins. PURE."""
    n = nom_normalise(nom)
    return len(n.split()) >= 2 and len(n) >= 8


def fiche_d_essai(nom) -> bool:
    """« Test Hors zone », « Essai … » : le nom COMMENCE par test / essai (« Tunisie Test et Mesure » est une société). PURE."""
    import re

    return bool(re.match(r"\s*(test|teset|essai|demo)\b", str(nom or "").strip(), flags=re.IGNORECASE))


def numeros_de(texte) -> set:
    """Tous les numéros à 8 chiffres d'un texte (mobiles et fixes, +216 retiré). PURE."""
    import re

    return set(re.findall(r"(?<!\d)(?:216)?(\d{8})(?!\d)", re.sub(r"[ .\-/]", "", str(texte or ""))))


def texte_sms_campagne(T: dict, nom_client: str, pourcent: float, code: str, fin, lien: str) -> str:
    from customization_app.modeles_sms import rendre

    return rendre(T["campagne_site"], {"nom_client": " ".join(str(nom_client or "").split()),
                                       "pourcent": _nombre(pourcent).replace(".", ","), "code": code,
                                       "date": formatdate(fin, "dd/MM/yyyy"), "lien_boutique": lien or "",
                                       "signature": T["signature"]})


def trier_campagne(fiches: list, acheteurs: set, deja: set, en_cours: set, geres: set, refus: set) -> tuple[list, dict]:
    """Qui reçoit le code de la campagne, parmi les fiches qui n'ont jamais commandé. PURE.
    `fiches` : [{client, nom, numeros (mobiles valables), creation, numero_d_un_acheteur, homonyme}], les plus récentes
    d'abord ; `acheteurs` : les numéros des clients qui ONT déjà commandé (une 2e fiche du même numéro n'est pas un
    nouveau client) ; `numero_d_un_acheteur` / `homonyme` : la fiche porte un autre numéro (fixe, adresse, contact) ou
    le nom complet d'un client qui a déjà commandé."""
    ecartes = {m: 0 for m in MOTIFS_CAMPAGNE}
    retenus, vus = [], set()
    for f in fiches:
        numeros = f.get("numeros") or []
        if f["client"] in geres:
            motif = "partenaire"
        elif f["client"] in refus:
            motif = "refus_sms"
        elif not numeros:
            motif = "sans_mobile"
        elif any(n in acheteurs for n in numeros) or f.get("numero_d_un_acheteur"):
            motif = "numero_d_un_acheteur"
        elif f.get("homonyme"):
            motif = "homonyme"
        elif fiche_d_essai(f.get("nom")):
            motif = "fiche_d_essai"
        elif numeros[0] in vus:
            motif = "numero_en_double"
        elif f["client"] in deja:
            motif = "deja_recu"
        elif f["client"] in en_cours:
            motif = "bon_en_cours"
        else:
            motif = None
        if motif:
            ecartes[motif] += 1
            continue
        vus.add(numeros[0])
        retenus.append({"client": f["client"], "nom": f["nom"], "numero": numeros[0]})
    return retenus, ecartes


def deja_servis(bons: list, lancee_le, maintenant, mois: int) -> set:
    """Les clients à ne pas resservir. PURE. `bons` : [(client, date de création de son code de campagne)].
    Un client déjà servi n'en reçoit un NOUVEAU qu'à un lancement SUIVANT (son code date d'avant le lancement en cours)
    et pas avant `mois` mois (sa décision du 05/12/2026 : 6 mois, soit deux campagnes par an au plus). Sans lancement en
    cours (`lancee_le` vide), on répond comme si elle était lancée maintenant. `mois` = 0 : jamais de 2e code."""
    from frappe.utils import add_months, get_datetime

    maintenant = get_datetime(maintenant)
    lancee = get_datetime(lancee_le) if lancee_le else maintenant
    limite = add_months(maintenant, -cint(mois)) if cint(mois) > 0 else None
    return {client for client, cree_le in bons
            if limite is None or get_datetime(cree_le) >= lancee or get_datetime(cree_le) > limite}


def candidats_campagne(cfg: dict | None = None, avant=None) -> tuple[list, dict]:
    """(tous les clients que la campagne doit encore servir, le compte des écartés). `avant` : seules les fiches créées
    avant ce moment (le lancement) — un client créé après n'entre pas dans la campagne."""
    from customization_app import partenaire_clients as PC
    from customization_app.Maintenance.relance_maintenance_sms import traiter_numero_tel

    cfg = cfg or B.reglages()
    rc = RC.config()
    pros = list(set(cfg["groupes_exclus_liste"]) | set(rc["groupes_b2b_liste"])) or [""]
    lignes = frappe.db.sql(
        """SELECT c.name, c.customer_name, c.custom_liste_telephone AS tel, c.mobile_no, c.creation, c.disabled,
                  COALESCE(c.customer_group, '') IN %(pros)s AS pro,
                  (EXISTS (SELECT 1 FROM `tabSales Order` so WHERE so.customer = c.name AND so.docstatus = 1)
                   OR EXISTS (SELECT 1 FROM `tabDelivery Note` dn WHERE dn.customer = c.name AND dn.docstatus = 1)
                   OR EXISTS (SELECT 1 FROM `tabSales Invoice` si WHERE si.customer = c.name AND si.docstatus = 1)) AS a_commande
           FROM `tabCustomer` c ORDER BY c.creation DESC""", {"pros": tuple(pros)}, as_dict=True)
    numeros = lambda l: traiter_numero_tel(l.tel or "") or traiter_numero_tel(l.mobile_no or "") or []   # noqa: E731
    # Tous les numéros d'une fiche : ses champs, ses adresses, ses contacts (fixes compris).
    tous = {l.name: numeros_de(l.tel) | numeros_de(l.mobile_no) for l in lignes}
    for requete in (
            """SELECT dl.link_name, CONCAT_WS(' ', a.phone, a.fax) FROM `tabAddress` a JOIN `tabDynamic Link` dl
               ON dl.parent = a.name AND dl.parenttype = 'Address' AND dl.link_doctype = 'Customer'""",
            """SELECT dl.link_name, CONCAT_WS(' ', ct.phone, ct.mobile_no) FROM `tabContact` ct JOIN `tabDynamic Link` dl
               ON dl.parent = ct.name AND dl.parenttype = 'Contact' AND dl.link_doctype = 'Customer'"""):
        for client, texte in frappe.db.sql(requete):
            if client in tous:
                tous[client] |= numeros_de(texte)
    # Ceux qui ont déjà commandé, fiche désactivée comprise : leurs mobiles, tous leurs numéros, leurs noms complets.
    acheteurs, numeros_acheteurs, noms_acheteurs = set(), set(), set()
    for l in lignes:
        if l.a_commande:
            acheteurs.update(numeros(l))
            numeros_acheteurs |= tous[l.name]
            if nom_complet(l.customer_name):
                noms_acheteurs.add(nom_normalise(l.customer_name))
    visees = [l for l in lignes if not l.disabled and not l.a_commande and not l.pro
              and (not avant or l.creation < frappe.utils.get_datetime(avant))]
    porteurs = {}
    for l in visees:
        for n in tous[l.name]:
            porteurs[n] = porteurs.get(n, 0) + 1
    fiches = [{"client": l.name, "nom": l.customer_name or l.name, "numeros": numeros(l), "creation": l.creation,
               "numero_d_un_acheteur": any(n in numeros_acheteurs and porteurs[n] < NUMERO_COLLECTIF for n in tous[l.name]),
               "homonyme": nom_complet(l.customer_name) and nom_normalise(l.customer_name) in noms_acheteurs}
              for l in visees]
    deja = deja_servis(frappe.get_all(B.DOCTYPE, filters={"liste_appel": ORIGINE_CAMPAGNE, "statut": ["!=", B.ANNULE]},
                                      fields=["client", "creation"], as_list=True, limit_page_length=0),
                       avant, now_datetime(), cfg.get("campagne_redite_mois"))
    en_cours = set(frappe.get_all(B.DOCTYPE, filters={"statut": B.EMIS, "valable_jusquau": [">=", nowdate()]}, pluck="client"))
    return trier_campagne(fiches, acheteurs, deja, en_cours, set(PC.clients_geres()), RC.clients_refus_sms())


def envoyer_campagne(dry_run: bool = False, today=None) -> dict:
    """Le passage du jour de la campagne : N clients au plus (réglage). `dry_run` : rien n'est écrit ni envoyé."""
    from customization_app import bons_email, modeles_sms

    today = getdate(today or nowdate())
    cfg = B.reglages()
    reste, ecartes = candidats_campagne(cfg, cfg.get("campagne_lancee_le") or None)
    limite = max(cint(cfg.get("campagne_max_par_jour")), 0)
    choisis = reste[:limite]
    T = modeles_sms.textes()
    lien = str(cfg.get("campagne_lien") or "").strip()
    pourcent, jours = flt(cfg.get("campagne_pourcent")) or 5, cint(cfg.get("campagne_validite_jours")) or 30
    if dry_run:
        fin = add_days(today, jours)
        return {"reste": len(reste), "candidats": len(choisis), "ecartes": ecartes, "simules": simulation(),
                "apercu": [dict(c, sms=texte_sms_campagne(T, c["nom"], pourcent, "AWXXXXX", fin, lien)) for c in choisis[:6]]}
    resume = _envoyer_les_codes(
        choisis, dict(cfg, offre_site_panier_max=0), today, titre="Campagne « jamais commandé »",   # sans plafond de panier
        texte=lambda nom, p, code, fin: texte_sms_campagne(T, nom, p, code, fin, lien),
        contenu_email=lambda nom, reduction, fin, code: bons_email.contenu_campagne(nom, reduction, fin, code, lien,
                                                                                  signature=T["signature"]),
        bon={"motif": MOTIF_CAMPAGNE, "origine": ORIGINE_CAMPAGNE, "pourcent": pourcent, "jours": jours,
             "note": "Campagne : client qui n'a jamais commandé."})
    resume.update(reste=len(reste) - resume["codes"], ecartes=ecartes)
    log("[Campagne jamais commandé] %d codes (%d e-mails), %d échecs, %d clients restants" % (
        resume["codes"], resume["emails"], resume["echecs"], resume["reste"]))
    return resume


def passage_campagne():
    """Le matin : rien tant que la campagne n'a pas été lancée par le bouton."""
    cfg = B.reglages()
    if not cfg.get("campagne_lancee_le"):
        return {"lancee": False}
    return envoyer_campagne()


def _direction():
    from customization_app import fiabilite_paiement as FP

    if not FP.est_direction():
        frappe.throw("Seule la direction peut lancer ou arrêter la campagne.", frappe.PermissionError)


@frappe.whitelist()
def etat_campagne():
    """Pour la page « Bilan des bons » : lancée ou non, combien de servis, combien il reste, le SMS."""
    frappe.only_for(("System Manager", "Relances"))
    cfg = B.reglages()
    r = envoyer_campagne(dry_run=True)
    envoyes = frappe.db.count(B.DOCTYPE, {"liste_appel": ORIGINE_CAMPAGNE, "statut": ["!=", B.ANNULE]})
    utilises = frappe.db.count(B.DOCTYPE, {"liste_appel": ORIGINE_CAMPAGNE, "statut": B.UTILISE})
    return {"lancee_le": cfg.get("campagne_lancee_le") or None, "pourcent": flt(cfg.get("campagne_pourcent")) or 5,
            "jours": cint(cfg.get("campagne_validite_jours")) or 30, "max_par_jour": cint(cfg.get("campagne_max_par_jour")),
            "redite_mois": cint(cfg.get("campagne_redite_mois")),
            "envoyes": envoyes, "utilises": utilises, "reste": r["reste"], "ecartes": r["ecartes"], "exemples": r["apercu"]}


@frappe.whitelist(methods=["POST"])
def lancer_campagne():
    """Le bouton « Lancer la campagne » : à partir du prochain passage du matin, N clients par jour reçoivent leur code."""
    _direction()
    frappe.db.set_single_value(B.CONFIG, "campagne_lancee_le", now_datetime())
    return etat_campagne()


@frappe.whitelist(methods=["POST"])
def arreter_campagne():
    """Arrête les envois ; les codes déjà partis restent valables. Relancée, elle reprend ; un client déjà servi ne
    reçoit un nouveau code que si le sien a plus de `campagne_redite_mois` mois (deja_servis)."""
    _direction()
    frappe.db.set_single_value(B.CONFIG, "campagne_lancee_le", None)
    return etat_campagne()


# ── Suivi : le code a-t-il servi ? ───────────────────────────────────────────

def suivre_les_codes(today=None) -> dict:
    """Relit les commandes du site (3 derniers jours) des clients qui ont un code en cours, et marque « Utilisé » le
    code retrouvé dessus, avec la commande et la remise. Puis, pour un code dont la date vient de passer, demande au
    site s'il a servi ailleurs (autre compte, commande pas encore arrivée ici). Dev : rien (aucun appel au site)."""
    today = getdate(today or nowdate())
    resume = {"utilises": 0, "ailleurs": 0}
    if simulation():
        return dict(resume, simule=True)
    bons = frappe.get_all(B.DOCTYPE, filters={"type_reduction": B.POURCENT_SITE, "statut": B.EMIS},
                          fields=["name", "client", "creation", "valable_jusquau"], limit_page_length=0)
    par_client = {}
    for b in bons:
        par_client.setdefault(b.client, []).append(b)
    if par_client:
        for so in frappe.get_all("Sales Order", filters={"customer": ["in", list(par_client)], "docstatus": ["<", 2],
                                                         "woocommerce_id": ["is", "set"],
                                                         "creation": [">=", add_days(today, -JOURS_SUIVI)]},
                                 fields=["name", "customer", "woocommerce_id", "transaction_date", "creation"]):
            try:
                commande = _appel("GET", "orders/%s" % so.woocommerce_id)
            except Exception:
                frappe.log_error(title="Offre du site — commande %s illisible" % so.name, message=frappe.get_traceback())
                continue
            for b in par_client[so.customer]:
                remise = code_utilise_dans(commande, b.name)
                if remise is not None and so.creation >= b.creation:
                    _marquer_utilise(b.name, so.customer, so.name, so.transaction_date, remise)
                    resume["utilises"] += 1
    # Codes dont la date vient de passer et que rien n'a marqués : ont-ils servi sur le site ?
    for b in frappe.get_all(B.DOCTYPE, filters={"type_reduction": B.POURCENT_SITE, "statut": ["in", [B.EMIS, B.EXPIRE]],
                                                "valable_jusquau": ["between", [add_days(today, -JOURS_SUIVI), add_days(today, -1)]]},
                            fields=["name", "client"], limit_page_length=0):
        try:
            trouves = _appel("GET", "coupons", params={"code": b.name.lower()})
        except Exception:
            frappe.log_error(title="Offre du site — code %s illisible" % b.name, message=frappe.get_traceback())
            continue
        if trouves and cint(trouves[0].get("usage_count")) > 0:
            _marquer_utilise(b.name, b.client, None, today, 0)
            resume["ailleurs"] += 1
    frappe.db.commit()
    return resume


def _marquer_utilise(bon: str, client: str, commande: str | None, jour, remise: float):
    frappe.db.set_value(B.DOCTYPE, bon, {"statut": B.UTILISE, "commande": commande, "utilise_le": jour, "montant_applique": flt(remise)})
    B._trace_client(client, ("🎁 Code du site %s utilisé sur la commande %s : − %s DT." % (bon, commande, _nombre(remise).replace(".", ",")))
                    if commande else "🎁 Code du site %s utilisé sur le site (commande non retrouvée ici)." % bon)


def pas_commencee(cfg: dict | None, jour) -> str | None:
    """L'offre du site n'a pas encore commencé → la phrase à montrer ; None si elle a commencé. PURE.

    Elle a SA date (`offre_site_date_debut`, sa demande du 06/12/2026 : il la règle lui-même selon ses arrivages),
    indépendante de celle du 3e SMS et du bon de fidélité. Date vidée : on retombe sur la date générale."""
    cfg = cfg or {}
    debut = cfg.get("offre_site_date_debut") or cfg.get("date_debut")
    if not debut or getdate(jour) >= getdate(debut):
        return None
    return "L’offre du site commence le %s." % formatdate(getdate(debut), "dd/MM/yyyy")


@frappe.whitelist(methods=["POST"])
def changer_la_date(date):
    """Le jour où l'offre du site commence, changé depuis la page « Bilan des bons » (direction seule)."""
    frappe.only_for("System Manager")
    jour = getdate(date)
    frappe.db.set_single_value(B.CONFIG, "offre_site_date_debut", jour)
    frappe.clear_cache(doctype=B.CONFIG)
    return {"debut": str(jour), "attente": pas_commencee({"offre_site_date_debut": jour}, nowdate())}


def passage_du_matin():
    cfg = B.reglages()
    suivi = suivre_les_codes()                       # même offre éteinte : les codes déjà partis sont suivis
    if not cint(cfg.get("offre_site_actif")):
        return {"actif": False, "suivi": suivi}
    attente = pas_commencee(cfg, nowdate())          # pas avant SON jour réglé
    if attente:
        return {"actif": True, "attente": attente, "suivi": suivi}
    return dict(envoyer(), suivi=suivi)


@frappe.whitelist()
def apercu():
    """Qui recevrait l'offre au prochain passage, et le SMS — sans rien écrire (page « Bilan des bons »)."""
    frappe.only_for(("System Manager", "Relances"))
    r = envoyer(dry_run=True)
    return {"candidats": r["candidats"], "ecartes": r["ecartes"], "exemples": r["apercu"][:6]}
