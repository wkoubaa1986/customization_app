"""SMS d'avis après un entretien (06/12/2026) — savoir si le client est content, et le dire sur Google.

SA DEMANDE (« vas-y pour le SMS d'avis après entretien », puis : « voici le lien, laisse-le paramétrable », « on
commence par les clients déjà fiables et on étend petit à petit », « le démarrage de l'avis, laisse-le paramétrable »,
« les "pas content" doivent être à moi, Néjib et Salma ») :

LE PARCOURS : le lendemain matin d'un entretien payé — bon de livraison validé portant de la main d'œuvre d'entretien
(M-E-…) —, le client reçoit UN SMS court avec un lien. La page du lien (/avis?c=…, sans connexion) lui pose une seule
question, deux gros boutons :
  - « Content »     → merci, et un bouton vers la fiche Google de la maison (réglage `avis_lien_google`) ;
  - « Pas content » → une case pour dire pourquoi ; les personnes du réglage (`avis_alertes`) voient aussitôt une barre
                      en haut de leur écran, avec le client, le technicien et son mot, jusqu'à ce que l'une d'elles
                      note ce qui a été fait.
Chaque SMS laisse une ligne « Avis Entretien » (client, bon de livraison, technicien, réponse, suite donnée) : la
mémoire de l'envoi et la source du bloc « Avis après entretien » de la page « Bilan des bons ».

DEUX RÈGLES DE GOOGLE, tenues ici : aucun bon n'est donné contre un avis (ce module ne crée jamais de bon), et le lien
Google reste proposé, en petit, à celui qui a répondu « Pas content » — on ne réserve pas l'avis aux contents.

QUI LE REÇOIT (`decision`) : le public réglé (`avis_public` : d'abord les clients au badge « Fiable », puis « Fiables
et à relancer », puis tous) ; jamais un pro ni un client du partenaire, jamais un client qui refuse les SMS, pas deux
SMS d'avis au même client en moins de `avis_redite_mois` mois (12), `avis_max_par_jour` clients par jour au plus.
Rien ne part avant `avis_date_debut` (02/01/2027), et seuls les entretiens payés à partir de ce jour comptent.

Réglages : « Config Bons Reduction », section « Avis après entretien » ; la date, le public et le lien se changent
aussi depuis « Bilan des bons ». Passage : chaque matin avec les bons (relance_bon.run_cron). Dev : SMS simulés.

`badges_du_public`, `decision`, `fenetre`, `pas_commence`, `lien_valide`, `texte_sms`, `nettoyer`, `resumer` et
`nouveau_jeton` sont PURES.
"""
from __future__ import annotations

import secrets

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import add_days, add_months, cint, formatdate, getdate, now_datetime, nowdate

from customization_app import bons_reduction as B

DOCTYPE = "Avis Entretien"
CONTENT, PAS_CONTENT = "Content", "Pas content"
FIABLES, FIABLES_ET_A_RELANCER, TOUS = "Clients fiables seulement", "Fiables et à relancer", "Tous les clients"
PUBLICS = (FIABLES, FIABLES_ET_A_RELANCER, TOUS)
JOURS_RATTRAPAGE = 7                # un passage manqué (dimanche, panne) est rattrapé sur une semaine
JOURS_LIEN = 60                     # le lien du SMS répond pendant deux mois
LONGUEUR_JETON = 8
MAX_COMMENTAIRE = 600
# Pourquoi un client ne reçoit pas le SMS, dans l'ordre où c'est décidé (un client écarté compte une fois).
MOTIFS = ("deja_demande", "public", "exclu", "refus_sms", "sans_mobile")
EVENEMENT = "avis_pas_content"      # temps réel : la barre des personnes prévenues se relit


def log(msg):
    from customization_app import relances_config as RC

    RC.journal("maintenance_sms").info(msg)


# ── Fonctions pures ──────────────────────────────────────────────────────────

def badges_du_public(public: str | None) -> set | None:
    """Les badges Entretien qui reçoivent le SMS ; None = tout le monde. Réglage inconnu ou vide : les fiables
    seulement (le plus prudent). PURE."""
    from customization_app.badges_client import FIABLE, RELANCER

    if public == TOUS:
        return None
    if public == FIABLES_ET_A_RELANCER:
        return {FIABLE, RELANCER}
    return {FIABLE}


def decision(c: dict) -> str | None:
    """Pourquoi ce client ne reçoit PAS le SMS d'avis pour cet entretien — None s'il le reçoit. PURE.
    c : {deja_demande, badge, badges (ceux du public, None = tous), exclu (phrase ou None), refus_sms, numero}."""
    if c.get("deja_demande"):
        return "deja_demande"
    if c.get("badges") is not None and c.get("badge") not in c["badges"]:
        return "public"
    if c.get("exclu"):
        return "exclu"
    if c.get("refus_sms"):
        return "refus_sms"
    if not c.get("numero"):
        return "sans_mobile"
    return None


def fenetre(today, delai: int, debut=None) -> tuple:
    """(du, au) : les jours d'entretien dont le SMS part aujourd'hui — `delai` jours après l'entretien (1 = le
    lendemain), une semaine de rattrapage, jamais avant le jour de démarrage. du > au = rien à envoyer. PURE."""
    today = getdate(today)
    au = getdate(add_days(today, -max(cint(delai), 0)))
    du = getdate(add_days(au, -JOURS_RATTRAPAGE))
    if debut:
        du = max(du, getdate(debut))
    return du, au


def pas_commence(cfg: dict | None, jour) -> str | None:
    """Les SMS d'avis n'ont pas encore commencé → la phrase à montrer ; None s'ils ont commencé. PURE.
    Ils ont LEUR date (`avis_date_debut`) ; vidée, on retombe sur la date générale des envois automatiques."""
    cfg = cfg or {}
    debut = cfg.get("avis_date_debut") or cfg.get("date_debut")
    if not debut or getdate(jour) >= getdate(debut):
        return None
    return "Les SMS d’avis commencent le %s." % getdate(debut).strftime("%d/%m/%Y")


def lien_valide(envoye_le, today) -> bool:
    """Le lien du SMS répond encore (deux mois). PURE."""
    return bool(envoye_le) and getdate(today) <= getdate(add_days(getdate(envoye_le), JOURS_LIEN))


def nouveau_jeton(existe=lambda jeton: False, hasard=secrets) -> str:
    """Le code du lien : 8 signes sans 0 / O / 1 / I (alphabet des bons), jamais déjà pris. PURE (hors `existe`)."""
    for _essai in range(50):
        jeton = "".join(hasard.choice(B.ALPHABET) for _i in range(LONGUEUR_JETON))
        if not existe(jeton):
            return jeton
    raise RuntimeError("Aucun code de lien libre après 50 essais.")


def texte_sms(T: dict, nom_client: str, lien: str) -> str:
    """Le SMS (modèle `avis_entretien`). PURE."""
    from customization_app import modeles_sms as M

    return M.rendre(T["avis_entretien"], {"nom_client": " ".join(str(nom_client or "").split()), "lien_avis": lien,
                                          "signature": T.get("signature")})


def nettoyer(texte) -> str:
    """Le mot du client : espaces resserrés, lignes vides retirées, 600 signes au plus. PURE."""
    lignes = [" ".join(l.split()) for l in str(texte or "").replace("\r", "\n").split("\n")]
    return "\n".join(l for l in lignes if l)[:MAX_COMMENTAIRE].strip()


def resumer(lignes: list) -> dict:
    """{total, techniciens} — par technicien : SMS envoyés, réponses, contents, pas contents, clics vers Google. PURE.
    `lignes` : [{technicien, reponse, google (il a ouvert le lien Google)}]."""
    def vide(titre):
        return {"titre": titre, "envoyes": 0, "reponses": 0, "contents": 0, "pas_contents": 0, "google": 0}

    total, par = vide("Tous"), {}
    for l in lignes or []:
        for cible in (total, par.setdefault(l.get("technicien") or "—", vide(l.get("technicien") or "—"))):
            cible["envoyes"] += 1
            if l.get("reponse") in (CONTENT, PAS_CONTENT):
                cible["reponses"] += 1
                cible["contents" if l["reponse"] == CONTENT else "pas_contents"] += 1
            if l.get("google"):
                cible["google"] += 1
    for cible in [total] + list(par.values()):
        cible["taux_reponse"] = round(100.0 * cible["reponses"] / cible["envoyes"], 1) if cible["envoyes"] else 0.0
    return {"total": total, "techniciens": sorted(par.values(), key=lambda t: (-t["envoyes"], t["titre"]))}


# ── Lecture ──────────────────────────────────────────────────────────────────

def lien_de(jeton: str) -> str:
    return frappe.utils.get_url("/avis?c=%s" % jeton)


def _entretiens_payes(du, au) -> dict:
    """{client: {bl, le, commande}} — le DERNIER bon de livraison d'entretien de chaque client sur la période."""
    out = {}
    for r in frappe.db.sql(
            """SELECT dn.customer, dn.name, dn.posting_date,
                      (SELECT MAX(i2.against_sales_order) FROM `tabDelivery Note Item` i2 WHERE i2.parent = dn.name) AS commande
               FROM `tabDelivery Note` dn
               WHERE dn.docstatus = 1 AND dn.is_return = 0 AND dn.posting_date BETWEEN %s AND %s
                 AND EXISTS (SELECT 1 FROM `tabDelivery Note Item` i WHERE i.parent = dn.name AND i.item_code LIKE %s)
               ORDER BY dn.posting_date ASC, dn.creation ASC""", (du, au, B.PREFIXE_MO + "%"), as_dict=True):
        out[r.customer] = {"bl": r.name, "le": getdate(r.posting_date), "commande": r.commande}
    return out


def _techniciens(commandes: list) -> dict:
    """{commande: {tache, employe, nom}} — la tâche de la commande (celle d'entretien d'abord, la plus récente)."""
    commandes = [c for c in commandes if c]
    if not commandes:
        return {}
    taches = frappe.get_all("Tache de travail", filters={"commande_client": ["in", commandes]},
                            fields=["name", "commande_client", "custom_choix_du_staff", "custom_type_dintervention", "starts_on"],
                            order_by="starts_on asc", limit_page_length=0)
    noms = dict(frappe.get_all("Employee", filters={"name": ["in", list({t.custom_choix_du_staff for t in taches if t.custom_choix_du_staff}) or [""]]},
                               fields=["name", "employee_name"], as_list=True))
    out = {}
    for t in taches:
        deja = out.get(t.commande_client)
        if deja and deja["entretien"] and t.custom_type_dintervention != "Entretien":
            continue
        out[t.commande_client] = {"tache": t.name, "employe": t.custom_choix_du_staff or None,
                                  "nom": noms.get(t.custom_choix_du_staff) or "",
                                  "entretien": t.custom_type_dintervention == "Entretien"}
    return out


def _deja_demandes(clients: list) -> dict:
    """{client: {bls, dernier}} — les SMS d'avis déjà partis à ces clients."""
    out = {}
    if clients:
        for a in frappe.get_all(DOCTYPE, filters={"client": ["in", clients]}, fields=["client", "bon_de_livraison", "envoye_le"],
                                limit_page_length=0):
            d = out.setdefault(a.client, {"bls": set(), "dernier": None})
            d["bls"].add(a.bon_de_livraison)
            if a.envoye_le and (not d["dernier"] or getdate(a.envoye_le) > d["dernier"]):
                d["dernier"] = getdate(a.envoye_le)
    return out


def candidats(today=None, cfg: dict | None = None, avant_le_debut: bool = False) -> tuple[list, dict]:
    """(les clients qui reçoivent le SMS aujourd'hui, le compte des écartés par motif).
    Chaque candidat : {client, nom, bl, le, tache, employe, technicien, badge, numero}. `avant_le_debut` (aperçu
    seulement) : on regarde les entretiens de la semaine même si le jour de démarrage n'est pas arrivé."""
    from customization_app import badges_client as BC
    from customization_app import relances_config as RC

    today = getdate(today or nowdate())
    cfg = cfg or B.reglages()
    ecartes = {m: 0 for m in MOTIFS}
    debut = None if avant_le_debut else (cfg.get("avis_date_debut") or cfg.get("date_debut"))
    du, au = fenetre(today, cint(cfg.get("avis_delai_jours")), debut)
    payes = _entretiens_payes(du, au) if du <= au else {}
    if not payes:
        return [], ecartes
    clients = list(payes)
    deja = _deja_demandes(clients)
    redite = cint(cfg.get("avis_redite_mois"))
    depuis = getdate(add_months(today, -redite)) if redite > 0 else None
    badges = badges_du_public(cfg.get("avis_public"))
    mesures = BC.mesures_entretien(clients, cfg, today)
    seuils = BC._seuils_entretien(cfg)
    refus_sms = RC.clients_refus_sms()
    noms = dict(frappe.get_all("Customer", filters={"name": ["in", clients]}, fields=["name", "customer_name"], as_list=True))
    retenus = []
    for client, e in payes.items():
        d = deja.get(client) or {"bls": set(), "dernier": None}
        c = {"deja_demande": e["bl"] in d["bls"] or bool(depuis and d["dernier"] and d["dernier"] > depuis),
             "badge": BC.badge_entretien(mesures.get(client), *seuils)["badge"], "badges": badges,
             "refus_sms": client in refus_sms, "numero": None}
        # les contrôles qui lisent la base seulement pour ceux qui ont passé les premiers
        if not c["deja_demande"] and (badges is None or c["badge"] in badges):
            c["exclu"] = B._client_exclu(client, cfg)
            if not c["exclu"] and not c["refus_sms"]:
                c["numero"] = B._numero(client)
        motif = decision(c)
        if motif:
            ecartes[motif] += 1
            continue
        retenus.append({"client": client, "nom": noms.get(client) or client, "bl": e["bl"], "le": e["le"],
                        "commande": e["commande"], "badge": c["badge"], "numero": c["numero"]})
    retenus.sort(key=lambda r: r["le"], reverse=True)       # les entretiens les plus récents d'abord
    limite = max(cint(cfg.get("avis_max_par_jour")), 0)
    ecartes["en_attente"] = max(len(retenus) - limite, 0)
    retenus = retenus[:limite]
    techniciens = _techniciens([r["commande"] for r in retenus])
    for r in retenus:
        t = techniciens.get(r["commande"]) or {}
        r.update({"tache": t.get("tache"), "employe": t.get("employe"), "technicien": t.get("nom") or ""})
    return retenus, ecartes


# ── Envoi ────────────────────────────────────────────────────────────────────

def envoyer(dry_run: bool = False, today=None, avant_le_debut: bool = False) -> dict:
    """Le passage du jour. `dry_run` : rien n'est écrit ni envoyé, on rend les SMS tels qu'ils partiraient."""
    from customization_app import modeles_sms
    from customization_app.customize_erpnext.doctype.compagne_sms.compagne_sms import envoyer_sms_verifie, simulation_dev

    today = getdate(today or nowdate())
    cfg = B.reglages()
    choisis, ecartes = candidats(today, cfg, avant_le_debut=bool(dry_run and avant_le_debut))
    T = modeles_sms.textes()
    resume = {"candidats": len(choisis), "sms": 0, "echecs": 0, "ecartes": ecartes}
    if dry_run:
        return dict(resume, apercu=[dict(c, le=str(c["le"]), sms=texte_sms(T, c["nom"], lien_de("X" * LONGUEUR_JETON))) for c in choisis])
    simulation = simulation_dev()
    for c in choisis:
        try:
            frappe.db.savepoint("avis_entretien")
            jeton = nouveau_jeton(lambda j: bool(frappe.db.exists(DOCTYPE, {"jeton": j})))
            texte = texte_sms(T, c["nom"], lien_de(jeton))
            # la ligne d'abord, le SMS ensuite : un lien parti a toujours sa page ; SMS refusé = la ligne est défaite
            doc = frappe.get_doc({"doctype": DOCTYPE, "client": c["client"], "bon_de_livraison": c["bl"], "entretien_le": c["le"],
                                  "tache": c["tache"], "technicien": c["employe"], "nom_technicien": c["technicien"],
                                  "badge": c["badge"], "envoye_le": today, "jeton": jeton, "sms_texte": texte})
            doc.insert(ignore_permissions=True)
            if simulation:
                etat = "simulé (dev) vers %s" % c["numero"]
            else:
                envoyer_sms_verifie(c["numero"], texte, tentatives=2)
                etat = "envoyé au %s" % c["numero"]
            frappe.db.set_value(DOCTYPE, doc.name, "sms_etat", etat, update_modified=False)
            frappe.db.commit()                       # un SMS parti ne doit jamais perdre sa ligne
            resume["sms"] += 1
        except Exception:
            resume["echecs"] += 1
            frappe.db.rollback(save_point="avis_entretien")
            frappe.log_error(title="SMS d'avis après entretien — %s" % c["client"], message=frappe.get_traceback())
    log("[Avis] passage — %d SMS, %d échecs, %d en attente de la limite du jour, écartés : %s" % (
        resume["sms"], resume["echecs"], ecartes.get("en_attente", 0), {k: v for k, v in ecartes.items() if v and k in MOTIFS}))
    return resume


def passage_du_matin():
    cfg = B.reglages()
    if not cint(cfg.get("avis_actif")):
        return {"actif": False}
    attente = pas_commence(cfg, nowdate())           # pas avant SON jour réglé
    if not attente and not str(cfg.get("avis_lien_google") or "").strip():
        attente = "Le lien de la fiche Google manque dans le réglage des bons."
    if attente:
        return {"actif": True, "attente": attente}
    return envoyer()


# ── La page du client (/avis?c=…, sans connexion) ────────────────────────────

CHAMPS_PAGE = ["name", "client", "nom_client", "entretien_le", "nom_technicien", "envoye_le", "reponse", "commentaire",
               "google_clique_le", "bon_de_livraison"]


def _avis(c) -> dict | None:
    """La ligne du lien, ou None : code inconnu, mal formé, ou lien de plus de deux mois."""
    jeton = str(c or "").strip().upper()
    if len(jeton) != LONGUEUR_JETON or any(s not in B.ALPHABET for s in jeton):
        return None
    a = frappe.db.get_value(DOCTYPE, {"jeton": jeton}, CHAMPS_PAGE, as_dict=True)
    return a if a and lien_valide(a.envoye_le, nowdate()) else None


def _lien_google() -> str:
    lien = str(B.reglages().get("avis_lien_google") or "").strip()
    return lien if lien.startswith(("https://", "http://")) else ""


def etat_page(c) -> dict:
    """Ce que la page montre : {valide, nom, le, technicien, reponse, commente, lien_google}. Ne lève jamais."""
    try:
        a = _avis(c)
        if not a:
            return {"valide": False}
        return {"valide": True, "nom": a.nom_client or "", "le": formatdate(a.entretien_le, "dd/MM/yyyy") if a.entretien_le else "",
                "technicien": a.nom_technicien or "", "reponse": a.reponse or "", "commente": bool((a.commentaire or "").strip()),
                "lien_google": _lien_google()}
    except Exception:
        frappe.log_error(title="Page d'avis — lecture", message=frappe.get_traceback())
        return {"valide": False}


def historique(client: str) -> list[dict]:
    """Les avis du client, le plus récent d'abord — pour l'historique client (📜) : la question posée, sa réponse,
    son mot, et la suite donnée à un « Pas content ». Un SMS resté sans réponse y figure aussi."""
    avis = frappe.get_all(DOCTYPE, filters={"client": client},
                          fields=["name", "entretien_le", "envoye_le", "nom_technicien", "reponse", "repondu_le", "commentaire",
                                  "google_clique_le", "traite", "traite_par", "traite_le", "suite", "bon_de_livraison"],
                          order_by="envoye_le desc, creation desc", limit_page_length=30)
    noms = {u.name: u.full_name for u in frappe.get_all("User", filters={"name": ["in", list({a.traite_par for a in avis if a.traite_par})]},
                                                         fields=["name", "full_name"])} if avis else {}
    return [{"avis": a.name, "entretien_le": str(a.entretien_le or ""), "envoye_le": str(a.envoye_le or "")[:10],
             "technicien": a.nom_technicien or "", "reponse": a.reponse or "", "repondu_le": str(a.repondu_le or "")[:10],
             "commentaire": a.commentaire or "", "google": bool(a.google_clique_le), "traite": bool(cint(a.traite)),
             "traite_par": noms.get(a.traite_par) or a.traite_par or "", "traite_le": str(a.traite_le or "")[:10],
             "suite": a.suite or "", "bl": a.bon_de_livraison or ""} for a in avis]


def _tracer(a: dict, texte: str):
    """Une ligne dans le fil de la fiche client. Ne bloque jamais la réponse. L'historique client (📜), lui, lit les
    avis dans leur DocType (`historique`) : il ne montre pas les lignes « Info » du fil."""
    try:
        frappe.get_doc({"doctype": "Comment", "comment_type": "Info", "reference_doctype": "Customer", "reference_name": a["client"],
                        "comment_by": "Page d’avis du client", "content": texte}).insert(ignore_permissions=True)
    except Exception:
        frappe.log_error(title="Avis après entretien — trace sur la fiche client", message=frappe.get_traceback())


def _prevenir():
    """La barre des personnes prévenues se relit tout de suite (après l'enregistrement)."""
    for utilisateur in destinataires():
        frappe.publish_realtime(EVENEMENT, {}, user=utilisateur, after_commit=True)


def _entretien_dit(a: dict) -> str:
    return "l’entretien du %s%s" % (formatdate(a["entretien_le"], "dd/MM/yyyy") if a.get("entretien_le") else "?",
                                    " (%s)" % a["nom_technicien"] if a.get("nom_technicien") else "")


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=40, seconds=60 * 60)
def repondre(c=None, reponse=None):
    """Le client touche « Content » ou « Pas content ». Il peut se reprendre : la dernière réponse compte."""
    a = _avis(c)
    if not a or reponse not in (CONTENT, PAS_CONTENT):
        return {"valide": False}
    if a.reponse != reponse:
        frappe.db.set_value(DOCTYPE, a.name, {"reponse": reponse, "repondu_le": now_datetime()})
        _tracer(a, ("⭐ Avis du client après %s : content." if reponse == CONTENT
                    else "😟 Avis du client après %s : PAS CONTENT. À rappeler.") % _entretien_dit(a))
        if PAS_CONTENT in (reponse, a.reponse):      # un mécontent de plus, ou un mécontent qui se reprend
            _prevenir()
    return dict(etat_page(c), reponse=reponse)


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=40, seconds=60 * 60)
def commenter(c=None, texte=None):
    """Le mot du client mécontent : ce qui n'a pas été."""
    a = _avis(c)
    mot = nettoyer(texte)
    if not a or a.reponse != PAS_CONTENT or not mot:
        return {"valide": bool(a), "commente": False}
    frappe.db.set_value(DOCTYPE, a.name, "commentaire", mot)
    _tracer(a, "😟 Le client dit, après %s : « %s »" % (_entretien_dit(a), frappe.utils.escape_html(mot).replace("\n", "<br>")))
    _prevenir()
    return {"valide": True, "commente": True}


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=40, seconds=60 * 60)
def clic_google(c=None):
    """Le client ouvre la fiche Google : on note seulement qu'il y est allé (Google ne dit pas s'il a écrit)."""
    a = _avis(c)
    if a and not a.google_clique_le:
        frappe.db.set_value(DOCTYPE, a.name, "google_clique_le", now_datetime(), update_modified=False)
    return {"valide": bool(a)}


# ── Les « Pas content » : la barre et la liste des personnes prévenues ───────

def destinataires(cfg: dict | None = None) -> list:
    """Les personnes qui voient les clients mécontents (réglage « Qui est prévenu d'un client pas content »)."""
    return list((cfg or B.reglages()).get("avis_alertes") or [])


def _est_prevenu() -> bool:
    return frappe.session.user in destinataires()


def _a_traiter() -> list:
    lignes = frappe.get_all(DOCTYPE, filters={"reponse": PAS_CONTENT, "traite": 0},
                            fields=["name", "client", "nom_client", "entretien_le", "nom_technicien", "tache", "bon_de_livraison",
                                    "commentaire", "repondu_le"], order_by="repondu_le asc", limit_page_length=0)
    return [{"avis": l.name, "client": l.client, "nom": l.nom_client or l.client, "le": str(l.entretien_le or ""),
             "technicien": l.nom_technicien or "", "tache": l.tache or "", "bl": l.bon_de_livraison or "",
             "commentaire": l.commentaire or "", "repondu_le": str(l.repondu_le or "")[:16],
             "telephone": B._numero(l.client) or ""} for l in lignes]


@frappe.whitelist()
def compteur():
    """Pour la barre : null si l'utilisateur n'est pas dans le réglage (rien ne s'affiche chez lui)."""
    if not _est_prevenu():
        return None
    lignes = _a_traiter()
    return {"n": len(lignes), "apercu": lignes[:1]}


@frappe.whitelist()
def a_traiter():
    if not _est_prevenu():
        frappe.throw(_("Cette liste est réservée aux personnes prévenues des clients mécontents."), frappe.PermissionError)
    return {"lignes": _a_traiter(), "peut_offrir": B.peut_offrir()}


@frappe.whitelist(methods=["POST"])
def traiter(avis, suite=None):
    """« C'est traité » : la personne note ce qu'elle a fait, le client sort de la barre."""
    if not _est_prevenu():
        frappe.throw(_("Non autorisé."), frappe.PermissionError)
    suite = nettoyer(suite)
    if not suite:
        frappe.throw(_("Écrivez en une phrase ce qui a été fait pour ce client."), title=_("Avis après entretien"))
    a = frappe.db.get_value(DOCTYPE, avis, ["name", "client", "reponse", "traite", "entretien_le", "nom_technicien"], as_dict=True)
    if not a or a.reponse != PAS_CONTENT:
        frappe.throw(_("Cet avis n'est pas (ou plus) un « Pas content »."), title=_("Avis après entretien"))
    if not cint(a.traite):
        frappe.db.set_value(DOCTYPE, a.name, {"traite": 1, "traite_par": frappe.session.user, "traite_le": now_datetime(), "suite": suite})
        qui = frappe.db.get_value("User", frappe.session.user, "full_name") or frappe.session.user
        B._trace_client(a.client, "✅ Client mécontent de %s — suite donnée par %s : %s" % (
            _entretien_dit(a), frappe.utils.escape_html(qui), frappe.utils.escape_html(suite).replace("\n", "<br>")))
        _prevenir()
    return {"avis": a.name, "reste": len(_a_traiter())}


# ── Page « Bilan des bons » ──────────────────────────────────────────────────

@frappe.whitelist()
def bilan():
    frappe.only_for(("System Manager", "Relances"))
    cfg = B.reglages()
    lignes = frappe.get_all(DOCTYPE, fields=["nom_technicien", "reponse", "google_clique_le"], limit_page_length=0)
    mecontents = frappe.get_all(DOCTYPE, filters={"reponse": PAS_CONTENT},
                                fields=["name", "nom_client", "entretien_le", "nom_technicien", "commentaire", "traite", "traite_par", "suite"],
                                order_by="repondu_le desc", limit_page_length=15)
    noms = dict(frappe.get_all("User", filters={"name": ["in", list(set(destinataires(cfg)) | {m.traite_par for m in mecontents if m.traite_par}) or [""]]},
                               fields=["name", "full_name"], as_list=True))
    return {"actif": bool(cint(cfg.get("avis_actif"))), "attente": pas_commence(cfg, nowdate()),
            "debut": str(cfg.get("avis_date_debut") or cfg.get("date_debut") or ""),
            "public": cfg.get("avis_public") if cfg.get("avis_public") in PUBLICS else FIABLES, "publics": list(PUBLICS),
            "lien": _lien_google(), "delai": cint(cfg.get("avis_delai_jours")), "redite": cint(cfg.get("avis_redite_mois")),
            "max_par_jour": cint(cfg.get("avis_max_par_jour")), "peut_regler": "System Manager" in frappe.get_roles(),
            "prevenus": [noms.get(u) or u for u in destinataires(cfg)],
            "resume": resumer([{"technicien": l.nom_technicien, "reponse": l.reponse, "google": bool(l.google_clique_le)} for l in lignes]),
            "mecontents": [{"avis": m.name, "nom": m.nom_client or "", "le": str(m.entretien_le or ""), "technicien": m.nom_technicien or "",
                            "commentaire": m.commentaire or "", "traite": bool(cint(m.traite)),
                            "traite_par": noms.get(m.traite_par) or m.traite_par or "", "suite": m.suite or ""} for m in mecontents]}


@frappe.whitelist(methods=["POST"])
def regler(date=None, public=None, lien=None):
    """Le jour de départ, le public et le lien Google, changés depuis « Bilan des bons » (direction seule)."""
    frappe.only_for("System Manager")
    if public not in PUBLICS:
        frappe.throw(_("Choisissez à qui le SMS d'avis est envoyé."), title=_("Avis après entretien"))
    lien = str(lien or "").strip()
    if not lien.startswith(("https://", "http://")):
        frappe.throw(_("Le lien de la fiche Google doit commencer par https://"), title=_("Avis après entretien"))
    frappe.db.set_single_value(B.CONFIG, {"avis_date_debut": getdate(date), "avis_public": public, "avis_lien_google": lien})
    frappe.clear_cache(doctype=B.CONFIG)
    return bilan()


@frappe.whitelist()
def apercu():
    """Qui recevrait le SMS au prochain passage, et le SMS — sans rien écrire (page « Bilan des bons »)."""
    frappe.only_for(("System Manager", "Relances"))
    cfg = B.reglages()
    attente = pas_commence(cfg, nowdate())
    r = envoyer(dry_run=True, avant_le_debut=bool(attente))      # avant le démarrage : ceux qui l'auraient reçu cette semaine
    return {"attente": attente, "jours": JOURS_RATTRAPAGE, "candidats": r["candidats"], "ecartes": r["ecartes"],
            "exemples": [{"nom": x["nom"], "le": x["le"], "technicien": x["technicien"], "badge": x["badge"], "sms": x["sms"]}
                         for x in r["apercu"][:6]]}
