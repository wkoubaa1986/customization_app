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

`charge_du_code`, `texte_sms` et `code_utilise_dans` sont PURES.
"""
from __future__ import annotations

import frappe
from frappe.utils import add_days, cint, flt, formatdate, getdate, now_datetime, nowdate

from customization_app import bons_reduction as B
from customization_app import relance_bon as RB
from customization_app import relances_config as RC

ORIGINE = "Offre du site automatique"       # champ « Liste d'appel » du bon : d'où il vient
JOURS_SANS_REDITE = 365
JOURS_SUIVI = 3                             # commandes du site relues sur 3 jours (le dimanche n'a pas de passage)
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
    # Seulement les clients dont TOUTES les adresses sont « Hors Secteur » : les autres relèvent du 3e SMS.
    concernes = {c: v for c, v in par_client.items()
                 if fiches.get(c) and (fiches[c].secteurs or "").strip() and not RB.dans_nos_secteurs(fiches[c].secteurs)}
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
                        "sms2_le": getdate(v["custom_sms_2"]), "gouvernorats": ", ".join(gouvernorats)})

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

def _creer_bon(c: dict, cfg: dict, today):
    doc = frappe.new_doc(B.DOCTYPE)
    doc.update({"client": c["client"], "motif": B.MOTIF_SITE, "type_reduction": B.POURCENT_SITE,
                "montant": flt(cfg.get("offre_site_pourcent")) or 10,
                "valable_jusquau": add_days(today, cint(cfg.get("offre_site_validite_jours")) or 30), "liste_appel": ORIGINE,
                "note": "Code du site : filtres dus, rien commandé depuis le 2e SMS du %s." % formatdate(c["sms2_le"], "dd/MM/yyyy")})
    doc.insert(ignore_permissions=True)
    return doc


def envoyer(dry_run: bool = False, today=None) -> dict:
    """Le passage du jour. `dry_run` : rien n'est écrit, créé ni envoyé ; on rend les SMS tels qu'ils partiraient."""
    from customization_app import bons_email, modeles_sms
    from customization_app.customize_erpnext.doctype.compagne_sms.compagne_sms import envoyer_sms_verifie
    from customization_app.Maintenance.relance_maintenance_sms import get_relance_config

    today = getdate(today or nowdate())
    cfg = B.reglages()
    choisis, ecartes = candidats(today, cfg)
    T = modeles_sms.textes()
    boutique, _phones = get_relance_config()
    pourcent = flt(cfg.get("offre_site_pourcent")) or 10
    simule = simulation()
    resume = {"candidats": len(choisis), "codes": 0, "emails": 0, "echecs": 0, "simules": simule, "ecartes": ecartes}
    apercu = []
    for c in choisis:
        if dry_run:
            fin = add_days(today, cint(cfg.get("offre_site_validite_jours")) or 30)
            apercu.append(dict(c, sms2_le=str(c["sms2_le"]), sms=texte_sms(T, c["nom"], pourcent, "AWXXXXX", fin, boutique)))
            continue
        frappe.db.savepoint("offre_site")
        try:
            bon = _creer_bon(c, cfg, today)
            creer_code_sur_le_site(bon, cfg)                 # lève : sans code sur le site, ni bon ni message
            texte = texte_sms(T, c["nom"], bon.montant, bon.name, bon.valable_jusquau, boutique)
            if simule:
                etat = "simulé (dev) vers %s" % c["numero"]
            else:
                envoyer_sms_verifie(c["numero"], texte, tentatives=2)
                etat = "envoyé au %s" % c["numero"]
            sujet, page = bons_email.contenu_offre_site(c["nom"], B.texte_reduction(bon.type_reduction, bon.montant),
                                                        bon.valable_jusquau, bon.name, boutique, signature=T["signature"])
            courriel = bons_email.envoyer(c["client"], sujet, page)
            frappe.db.set_value(B.DOCTYPE, bon.name, {"sms_texte": texte, "sms_envoye_le": now_datetime()})
            bons_email.noter_sur_le_bon(bon.name, courriel)
            B._trace_client(c["client"], "🎁 Code du site %s offert : %s, valable jusqu'au %s. SMS : %s. E-mail : %s." % (
                bon.name, B.texte_reduction(bon.type_reduction, bon.montant), formatdate(bon.valable_jusquau, "dd/MM/yyyy"),
                etat, courriel["etat"]))
            frappe.db.commit()                               # un code créé sur le site ne doit jamais perdre son bon
            resume["codes"] += 1
            resume["emails"] += 1 if bons_email.parti(courriel) else 0
        except Exception:
            # Le code est peut-être déjà sur le site alors que le SMS n'est pas parti : sans bon ici il ne sert à
            # personne (le client ne le connaît pas), et le client sera repris au prochain passage avec un autre code.
            resume["echecs"] += 1
            frappe.db.rollback(save_point="offre_site")
            frappe.log_error(title="Offre du site — %s" % c["client"], message=frappe.get_traceback())
    log("[Offre du site] %s — %d codes (%d e-mails), %d échecs, %d en attente de la limite du jour, écartés : %s" % (
        "APERÇU" if dry_run else "passage", len(choisis) if dry_run else resume["codes"], resume["emails"], resume["echecs"],
        ecartes.get("en_attente", 0), {k: v for k, v in ecartes.items() if v and k in MOTIFS}))
    return dict(resume, apercu=apercu) if dry_run else resume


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


def passage_du_matin():
    cfg = B.reglages()
    suivi = suivre_les_codes()                       # même offre éteinte : les codes déjà partis sont suivis
    if not cint(cfg.get("offre_site_actif")):
        return {"actif": False, "suivi": suivi}
    attente = B.pas_commence(cfg, nowdate())         # pas avant le jour réglé
    if attente:
        return {"actif": True, "attente": attente, "suivi": suivi}
    return dict(envoyer(), suivi=suivi)


@frappe.whitelist()
def apercu():
    """Qui recevrait l'offre au prochain passage, et le SMS — sans rien écrire (page « Bilan des bons »)."""
    frappe.only_for(("System Manager", "Relances"))
    r = envoyer(dry_run=True)
    return {"candidats": r["candidats"], "ecartes": r["ecartes"], "exemples": r["apercu"][:6]}
