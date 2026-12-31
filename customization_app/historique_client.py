"""Historique d'un client pour l'opératrice qui l'appelle (demande utilisateur du 07/10/2026).

Un seul panneau, ouvert par le bouton 📜 de « Liste Appelle Entretien », « Liste Appels Rattrapage » et
« Commandes à traiter » : pièces à proposer, interventions à venir, appels et commentaires, interventions passées,
échéancier d'entretien (avec ses actions), achats, bons de réduction (04/12/2026 : offerts, utilisés, expirés).

D'OÙ VIENT CHAQUE LIGNE (cartographié sur la base de prod du 07/10/2026)
-------------------------------------------------------------------------
- Appels des listes : `Appelle Client` (ligne d'une « Liste Appelle Entretien »). La ligne ne dit ni QUI ni QUAND :
  on le lit dans le suivi des modifications de la liste (`tabVersion`, track_changes actif) — 99 % des lignes appelées
  y figurent. `modified_by` de la liste ne vaut rien : c'est presque toujours Administrator (validation du cron 07:00).
- Appels sans réponse : commentaires « 📵 … » des tâches (Liste Appels Rattrapage), « 📞 Appel au … » (le technicien
  appelle depuis Ma journée), champs `custom_appel_1/2_sans_reponse` des commandes web.
- Commentaires : ceux écrits par une personne sur le client, ses commandes et ses tâches. Les traces posées par le code
  (📨, 📲, 🗺️, 🧹…) sont écartées. Les notes écrites sur une LISTE d'appels ne disent pas de quel client elles parlent :
  elles ne sont pas reprises — d'où la « note d'appel », enregistrée sur la fiche client.
- Échéancier : lignes de `Maintenance Schedule Detail` (SMS 1 et 2 avec leur statut, 1er appel, appelé, réalisée par
  quelle commande) + commentaires Info de l'échéancier (📅 décalage, 🧹 visites retirées) et du client (⏸️ / ✅).
  ⚠️ Avant le 07/10/2026, un décalage effaçait les SMS et appels des visites repoussées SANS TRACE : l'historique ancien
  de l'échéancier est donc incomplet. Depuis, chaque décalage laisse un commentaire 📅.

LECTURE SEULE, sauf `ajouter_note`.
"""
from __future__ import annotations

import html as html_lib
import json
import re

import frappe
from frappe import _
from frappe.utils import cint, get_datetime, getdate, now_datetime, nowdate, strip_html

from customization_app import fiche_retours, pieces_a_changer as PC

PLACEHOLDER_RAPPORT = "Indiquez vos remarques sur l'intervention et le client:"
TYPES_HORS_CLIENT = ("Congé", "Jour de récupération", "Tournée commerciale")
# Débuts de commentaires posés par le code (en plus de commentaires_commande.AUTOMATIQUES).
AUTOMATIQUES = ("SMS d'annulation", "SMS d’annulation", "BL consolidé", "📨", "📲", "🤝", "↩️", "📱", "✅", "⏸️", "🧹",
                "🔁", "🗺️", "🗺", "📅", "🔔", "🗄️", "❌ Commande ")
# Commentaires de la fiche client repris dans le journal de l'échéancier : lassitude (⏸️ / ✅), et depuis le 26/11/2026 les
# annulations d'échéancier (🗄️ nuit, 🧹 héritage, ↩️ machine rendue / revenue, ❌ commande annulée).
CONTACT_RDV = "📅 RDV · "
JOURNAL_ECHEANCIER = ("⏸️", "✅", "🗄️", "🧹", "↩️", "❌", CONTACT_RDV)
APPELS = ("📵", "📞")
RELANCES = ("[RELANCE-PAIEMENT]", "[RELANCE-RAS]")
CHAMPS_LISTE = ("a_été_appelé", "resume_appel", "reponse_client", "intéressé_par_le_service_dentretien",
                "intéressé_par_le_service_de_relance")
LIMITE = 60
LIMITE_MAXIMUM = 500


# Le compte du partenaire (rôle « Partenaire » seul) exécute des tâches chez nos clients, mais leur historique
# (achats, échéancier, appels) reste à nous.
ROLES_INTERNES = {"Sales User", "Sales Manager", "Maintenance Manager", "System Manager"}


def _autorise() -> bool:
    roles = set(frappe.get_roles())
    if "Partenaire" in roles and not roles & ROLES_INTERNES:
        return False
    return bool(frappe.has_permission("Customer", "read"))


def _guard(client: str):
    if not client or not frappe.db.exists("Customer", client):
        frappe.throw(_("Client introuvable : {0}").format(client))
    if not _autorise():
        frappe.throw(_("Accès non autorisé"), frappe.PermissionError)


def texte(html: str, longueur: int = 600) -> str:
    """Texte lisible d'un commentaire (sans HTML), tronqué. PURE."""
    # html.unescape : une note saisie ici est échappée à l'écriture (&apos;, &lt;…) et doit se relire en clair.
    t = html_lib.unescape(strip_html(html or "")).replace("\xa0", " ")
    t = re.sub(r"\s+", " ", t).strip()
    return t if len(t) <= longueur else t[: longueur - 1].rstrip() + "…"


def nature_commentaire(t: str) -> str:
    """'appel' | 'relance' | 'auto' | 'note'. PURE."""
    t = (t or "").lstrip()
    if t.startswith(APPELS):
        return "appel"
    if t.startswith(RELANCES):
        return "relance"
    if t.startswith(AUTOMATIQUES):
        return "auto"
    return "note"


def premiers_passages(versions: list, lignes: set) -> dict:
    """{nom de ligne: {"par", "le", "champs"}} — la PREMIÈRE modification de chaque ligne d'appel. PURE.

    `versions` : [{"owner", "creation", "data"}] triées par date ; `data` = JSON du suivi Frappe, dont
    `row_changed` = [[table, idx, nom de ligne, [[champ, avant, après], …]], …]."""
    out = {}
    for v in versions:
        try:
            data = json.loads(v["data"]) if isinstance(v["data"], str) else (v["data"] or {})
        except ValueError:
            continue
        for rc in data.get("row_changed") or []:
            if len(rc) < 4 or rc[2] not in lignes or rc[2] in out:
                continue
            champs = {c[0]: c[2] for c in rc[3] or [] if len(c) >= 3 and c[0] in CHAMPS_LISTE}
            if champs:
                out[rc[2]] = {"par": v["owner"], "le": v["creation"], "champs": champs}
    return out


def passages_appels(versions: list, lignes: set) -> dict:
    """Étapes datées des lignes d'appel, avec leur état à cet instant (sans état actuel). PURE.

    Une correction de texte/préférence n'est pas une nouvelle tentative d'appel. Les changements
    administratifs, remises à zéro et valeurs inchangées n'ajoutent aucun appel à la chronologie.
    """
    changements, initiaux = [], {}
    for v in sorted(versions, key=lambda x: str(x.get("creation") or "")):
        try:
            data = json.loads(v["data"]) if isinstance(v.get("data"), str) else (v.get("data") or {})
        except (ValueError, TypeError):
            continue
        if not isinstance(data, dict):
            continue
        for rc in data.get("row_changed") or []:
            if not isinstance(rc, (list, tuple)) or len(rc) < 4 or rc[2] not in lignes:
                continue
            champs = {}
            for c in rc[3] or []:
                if len(c) < 3 or c[0] not in CHAMPS_LISTE:
                    continue
                avant, apres = c[1], c[2]
                if c[0] == "a_été_appelé":
                    avant, apres = cint(avant), cint(apres)
                else:
                    avant, apres = texte(str(avant or "")), texte(str(apres or ""))
                initiaux.setdefault(rc[2], {}).setdefault(c[0], avant)
                if avant != apres:
                    champs[c[0]] = apres
            if champs:
                changements.append((rc[2], v, champs))
    etats = {nom: dict(champs) for nom, champs in initiaux.items()}
    out = {}
    for nom, v, champs in changements:
        etat = etats[nom]
        etat.update(champs)
        # La remise à zéro d'une ancienne liste n'est ni un appel ni une nouvelle réponse.
        if not any(champs.values()):
            continue
        appel = bool(champs.get("a_été_appelé") or champs.get("resume_appel"))
        titre = "" if appel else (
            "Compte rendu complété" if champs.get("reponse_client") else "Préférence mise à jour")
        out.setdefault(nom, []).append({"par": v.get("owner") or "", "le": str(v.get("creation") or ""),
                                        "champs": dict(etat), "genre": "appel" if appel else "note", "titre": titre})
    return out


# ── Lecture ───────────────────────────────────────────────────────────────────

def _noms_utilisateurs(users: set) -> dict:
    users = {u for u in users if u}
    if not users:
        return {}
    return dict(frappe.db.sql("SELECT name, COALESCE(NULLIF(full_name, ''), name) FROM `tabUser` WHERE name IN %(u)s",
                              {"u": list(users)}))


def entete(client: str) -> dict:
    c = frappe.db.get_value("Customer", client, ["name", "customer_name", "customer_group", "custom_liste_telephone",
                                                 "custom_statut_relance", "custom_gere_par_partenaire"], as_dict=True) or {}
    return {"name": c.get("name"), "nom": c.get("customer_name") or client, "groupe": c.get("customer_group"),
            "telephone": (c.get("custom_liste_telephone") or "").replace("\n", " · ").strip(" ·"),
            "statut_relance": c.get("custom_statut_relance"), "partenaire": cint(c.get("custom_gere_par_partenaire"))}


def _taches(client: str) -> list:
    return frappe.db.sql(
        """SELECT t.name, t.custom_type_dintervention AS type, t.status, t.starts_on, t.commande_client,
                  COALESCE(e.employee_name, t.custom_employé) AS employe, t.rapport_visite, t.raison_annulation, t.subject,
                  so.status AS commande_statut, so.grand_total AS commande_total
           FROM `tabTache de travail` t
           LEFT JOIN `tabEmployee` e ON e.name = t.custom_choix_du_staff
           LEFT JOIN `tabSales Order` so ON so.name = t.commande_client
           WHERE t.custom_client = %(c)s AND IFNULL(t.custom_type_dintervention, '') NOT IN %(hors)s
           ORDER BY t.starts_on DESC""",
        {"c": client, "hors": TYPES_HORS_CLIENT}, as_dict=True)


def interventions(taches: list, limite: int | None = LIMITE) -> tuple[list, list]:
    """→ (à venir, passées). Une tâche ouverte dont la date est passée est « non réalisée »."""
    maintenant = now_datetime()
    a_venir, passees = [], []
    for t in taches:
        rapport = (t.rapport_visite or "").strip()
        if rapport == PLACEHOLDER_RAPPORT:
            rapport = ""
        ligne = {"name": t.name, "type": t.type or "", "status": t.status, "date": str(t.starts_on or ""),
                 "commande": t.commande_client or "", "employe": t.employe or "", "rapport": texte(rapport, 400),
                 "raison_annulation": t.raison_annulation or "", "sujet": texte(t.subject or "", 200),
                 # la commande liée, dite en clair sur la carte (18/11/2026) : son statut et son montant
                 "commande_statut": t.get("commande_statut") or "",
                 "commande_total": float(t.get("commande_total") or 0) if t.get("commande_client") else None}
        if t.status == "Open" and t.starts_on and get_datetime(t.starts_on) >= maintenant:
            a_venir.append(ligne)
        else:
            if t.status == "Open":
                ligne["status"] = "Non réalisée"
            passees.append(ligne)
    a_venir.sort(key=lambda x: x["date"])
    return a_venir, passees if limite is None else passees[:limite]


def _appels_des_listes(client: str) -> list:
    rows = frappe.db.sql(
        """SELECT a.name, a.parent, l.type_liste, l.date, l.docstatus, a.`a_été_appelé` AS appele, a.resume_appel,
                  a.reponse_client, a.`intéressé_par_le_service_dentretien` AS entretien
           FROM `tabAppelle Client` a JOIN `tabListe Appelle Entretien` l ON l.name = a.parent
           WHERE a.client = %(c)s AND l.docstatus < 2
           ORDER BY l.date DESC""", {"c": client}, as_dict=True)
    if not rows:
        return []
    listes = list({r.parent for r in rows})
    noms = {r.name for r in rows}
    conditions = " OR ".join(["data LIKE %s"] * len(noms))
    versions = frappe.db.sql(
        f"""SELECT owner, creation, data FROM `tabVersion`
            WHERE ref_doctype = 'Liste Appelle Entretien' AND docname IN %s AND ({conditions})
            ORDER BY creation""",
        tuple([tuple(listes)] + ['%"' + n + '"%' for n in noms]), as_dict=True)
    passages = passages_appels(versions, noms)
    out = []
    for r in rows:
        etapes = passages.get(r.name) or []
        for p in etapes:
            champs = p["champs"]
            resultat = champs.get("resume_appel") or "appel enregistré"
            details = ["%s : %s" % (libelle, champs[champ]) for champ, libelle in (
                ("intéressé_par_le_service_dentretien", "Entretien"),
                ("intéressé_par_le_service_de_relance", "Relance")) if champs.get(champ)]
            out.append({"date": p["le"], "genre": p["genre"], "par": p["par"], "source": r.parent,
                        "doctype": "Liste Appelle Entretien", "date_source": "version", "date_estimee": False,
                        "titre": "%s — %s" % (r.type_liste or "Liste", resultat) if p["genre"] == "appel" else p["titre"],
                        "texte": texte(champs.get("reponse_client") or "", 400),
                        "detail": " · ".join(details)})
        if not cint(r.appele) and not r.resume_appel:
            if r.docstatus == 0:
                titre = "À rappeler — liste %s en cours" if any(p["genre"] == "appel" for p in etapes) else (
                    "Dans la liste %s en cours — pas encore appelé")
                out.append({"date": str(r.date or ""), "genre": "liste", "par": "", "source": r.parent,
                            "titre": titre % (r.type_liste or ""),
                            "texte": ""})
            continue
        if any(p["genre"] == "appel" for p in etapes):
            continue
        out.append({"date": str(r.date or ""), "genre": "appel", "par": "",
                    "source": r.parent, "titre": "%s — %s" % (r.type_liste or "Liste", r.resume_appel or "appelé"),
                    "doctype": "Liste Appelle Entretien", "date_source": "liste", "date_estimee": True,
                    "historique_partiel": True,
                    "texte": texte(r.reponse_client or "", 400),
                    "detail": "Date de la liste ; date et auteur de l’appel non enregistrés."})
    return out


def tracer_rdv(client, visite, moyen, objet, resultat):
    """Trace de service sur la fiche client, indépendante des relances de maintenance.

    Ni texte du SMS, ni numéro, ni lien. Une ligne par geste, conservée si la tâche est supprimée.
    """
    contenu = f"{CONTACT_RDV}{moyen} · {objet} du {getdate(visite):%d/%m/%Y} · {resultat}"
    frappe.get_doc(dict(doctype="Comment", comment_type="Info", reference_doctype="Customer",
                        reference_name=client, content=contenu)).insert(ignore_permissions=True)


def _contacts_rdv(client):
    lignes = frappe.get_all("Comment", filters={"reference_doctype": "Customer", "reference_name": client,
                            "comment_type": "Info", "content": ["like", CONTACT_RDV + "%"]},
                            fields=["creation", "owner", "content"], limit_page_length=0)
    out = []
    for c in lignes:
        contenu = texte(c.content)
        if not contenu.startswith(CONTACT_RDV):
            continue
        moyen, _, detail = contenu[len(CONTACT_RDV):].partition(" · ")
        out.append({"date": str(c.creation), "genre": "rdv", "moyen": moyen, "par": c.owner,
                    "source": "", "doctype": "Customer", "titre": moyen + " · Rendez-vous", "texte": detail,
                    "date_source": "commentaire", "date_estimee": False})
    return out


def _commentaires(client: str, commandes: list, taches: list) -> list:
    cibles = [("Customer", [client]), ("Sales Order", commandes), ("Tache de travail", taches)]
    out = _contacts_rdv(client)
    for doctype, noms in cibles:
        if not noms:
            continue
        for c in frappe.get_all("Comment", filters={"reference_doctype": doctype, "reference_name": ["in", noms],
                                                     "comment_type": "Comment"},
                                fields=["reference_name", "content", "creation", "owner"], limit_page_length=0):
            t = texte(c.content)
            nature = nature_commentaire(t)
            if not t or nature == "auto":
                continue
            if nature == "relance":
                t = t.replace("[RELANCE-PAIEMENT]", "Relance paiement").replace("[RELANCE-RAS]", "Relance retenue")
            out.append({"date": str(c.creation), "genre": "appel" if nature == "appel" else nature, "par": c.owner,
                        "date_source": "commentaire", "date_estimee": False,
                        "source": c.reference_name if doctype != "Customer" else "", "doctype": doctype,
                        "titre": {"appel": "Appel", "relance": "Relance", "note": "Commentaire"}[nature], "texte": t})
    return out


def _appels_commandes(commandes: list) -> list:
    if not commandes:
        return []
    out = []
    for so in frappe.get_all("Sales Order", filters={"name": ["in", commandes]},
                             fields=["name", "custom_appel_1_sans_reponse", "custom_appel_2_sans_reponse"],
                             limit_page_length=0):
        for champ, rang in (("custom_appel_1_sans_reponse", "1er"), ("custom_appel_2_sans_reponse", "2e")):
            if so.get(champ):
                out.append({"date": str(so.get(champ)), "genre": "appel", "par": "", "source": so.name,
                            "date_source": "commande", "date_estimee": False,
                            "doctype": "Sales Order", "titre": "📵 %s appel sans réponse (commande)" % rang, "texte": ""})
    return out


def appels_et_commentaires(client: str, commandes: list, taches: list, limite: int | None = LIMITE) -> list:
    tout = _appels_des_listes(client) + _commentaires(client, commandes, taches) + _appels_commandes(commandes)
    # Un client sur plusieurs échéanciers avait une ligne PAR échéancier dans les anciennes listes : le même appel,
    # répété. On garde un exemplaire par source, résultat, auteur et instant exact.
    vus, uniques = set(), []
    for x in tout:
        cle = (x["source"], x["titre"], x["texte"], x["date"], x["par"], x.get("detail", ""))
        if cle not in vus:
            vus.add(cle)
            uniques.append(x)
    tout = uniques
    noms = _noms_utilisateurs({x["par"] for x in tout})
    for x in tout:
        x["par"] = noms.get(x["par"], x["par"])
    tout.sort(key=lambda x: x["date"], reverse=True)
    return tout if limite is None else tout[:limite]


def echeancier(client: str) -> dict:
    """Échéanciers du client : machines, visites (passées et prochaines) avec leurs actions, et journal. Depuis le 26/11/2026
    les échéanciers ANNULÉS sont rendus aussi (annule = True, avec la raison) : la nuit, l'annulation d'une commande, un
    retour ou « pas de système » annulent au lieu de supprimer, et l'opératrice doit voir pendant l'appel ce qu'il est
    devenu."""
    ms = frappe.get_all("Maintenance Schedule", filters={"customer": client, "docstatus": ["in", (1, 2)]},
                        fields=["name", "transaction_date", "docstatus"], order_by="docstatus asc, transaction_date desc",
                        limit_page_length=0)
    if not ms:
        return {"echeanciers": [], "journal": []}
    noms = [m.name for m in ms]
    machines = {}
    for it in frappe.get_all("Maintenance Schedule Item", filters={"parent": ["in", noms]},
                             fields=["parent", "item_code", "item_name", "sales_order", "start_date"], limit_page_length=0):
        machines.setdefault(it.parent, []).append({"item_code": it.item_code, "item_name": it.item_name,
                                                   "commande": it.sales_order or "", "depuis": str(it.start_date or "")})
    horizon = str(getdate(frappe.utils.add_days(nowdate(), 200)))
    annules = {m.name for m in ms if m.docstatus == 2}
    visites = {}
    for d in frappe.get_all("Maintenance Schedule Detail", filters={"parent": ["in", noms]},
                            fields=["parent", "item_code", "scheduled_date", "actual_date", "completion_status",
                                    "custom_sms_1", "custom_sms1_status", "custom_sms_2", "custom_sms2_status",
                                    "custom_1er_appel", "custom_appelle", "custom_sales_order"],
                            order_by="scheduled_date asc", limit_page_length=0):
        if str(d.scheduled_date or "") > horizon:
            continue
        faite = bool(d.actual_date) or d.completion_status == "Fully Completed"
        etat = "réalisée" if faite else "annulée" if d.parent in annules else (
            "à venir" if str(d.scheduled_date or "") > nowdate() else "en attente")
        visites.setdefault(d.parent, []).append({
            "item_code": d.item_code, "prevue": str(d.scheduled_date or ""), "faite_le": str(d.actual_date or ""),
            "etat": etat, "commande": d.custom_sales_order or "",
            "sms1": str(d.custom_sms_1 or ""), "sms1_statut": d.custom_sms1_status or "",
            "sms2": str(d.custom_sms_2 or ""), "sms2_statut": d.custom_sms2_status or "",
            "premier_appel": str(d.custom_1er_appel or ""), "appele": str(d.custom_appelle or "")})
    journal, raisons = [], {}
    # « Comment » aussi : les retours de machine et l'annulation de commande commentent l'échéancier ainsi (26/11/2026).
    for c in frappe.get_all("Comment", filters={"reference_doctype": "Maintenance Schedule", "reference_name": ["in", noms],
                                                 "comment_type": ["in", ("Info", "Comment")]},
                            fields=["reference_name", "content", "creation"], order_by="creation desc", limit_page_length=0):
        t = texte(c.content, 500)
        journal.append({"date": str(c.creation), "source": c.reference_name, "texte": t})
        if c.reference_name in annules and c.reference_name not in raisons and t.startswith(("🗄️", "🧹", "↩️", "❌", "📵")):
            raisons[c.reference_name] = t
    for c in frappe.get_all("Comment", filters={"reference_doctype": "Customer", "reference_name": client,
                                                 "comment_type": "Info"},
                            fields=["content", "creation"], limit_page_length=0):
        t = texte(c.content, 500)
        if t.startswith(JOURNAL_ECHEANCIER):
            journal.append({"date": str(c.creation), "source": "", "texte": t})
    journal.sort(key=lambda x: x["date"], reverse=True)
    return {"echeanciers": [{"name": m.name, "depuis": str(m.transaction_date or ""), "machines": machines.get(m.name, []),
                             "visites": visites.get(m.name, []), "annule": m.docstatus == 2,
                             "raison": raisons.get(m.name, "")} for m in ms],
            "journal": journal[:30]}


def achats(client: str, limite: int | None = 40) -> list:
    lignes = frappe.db.sql(
        """SELECT so.name, so.transaction_date, so.delivery_date, so.status, so.grand_total, so.currency,
                  soi.item_code, soi.item_name, soi.qty, i.item_group
           FROM `tabSales Order` so JOIN `tabSales Order Item` soi ON soi.parent = so.name
           LEFT JOIN `tabItem` i ON i.name = soi.item_code
           WHERE so.customer = %(c)s AND so.docstatus = 1
           ORDER BY so.transaction_date DESC, so.name, soi.idx""", {"c": client}, as_dict=True)
    commandes = {}
    for l in lignes:
        c = commandes.setdefault(l.name, {"name": l.name, "date": str(l.delivery_date or l.transaction_date or ""),
                                          "date_commande": str(l.transaction_date or ""),
                                          "livraison_prevue": str(l.delivery_date or ""), "devise": l.currency or "",
                                          "status": l.status, "total": l.grand_total, "articles": []})
        machine = PC.machine_de_la_ligne(l.item_code, l.item_group, [])
        c["articles"].append({"code": l.item_code, "nom": l.item_name, "qte": l.qty, "machine": bool(machine),
                              "main_doeuvre": (l.item_group or "") == "Main d’œuvre"})
    toutes = list(commandes.values())
    return toutes if limite is None else toutes[:limite]


def resume_historique(appels: list, a_venir: list, interventions_passees: list, maintenant=None) -> dict:
    """Résumé calculé avant pagination, seulement à partir d'événements datés et pertinents. PURE."""
    maintenant = get_datetime(maintenant or now_datetime())
    contacts = [a for a in appels if a.get("genre") == "appel" and a.get("date")
                and not a.get("date_estimee") and get_datetime(a["date"]) <= maintenant]
    realisees = [t for t in interventions_passees if t.get("status") == "Completed" and t.get("date")
                 and get_datetime(t["date"]) <= maintenant]
    prochaines = [t for t in a_venir if t.get("status") == "Open" and t.get("date")
                  and get_datetime(t["date"]) >= maintenant]
    return {"dernier_contact": max(contacts, key=lambda x: get_datetime(x["date"]), default=None),
            "derniere_intervention": max(realisees, key=lambda x: get_datetime(x["date"]), default=None),
            "prochain_rdv": min(prochaines, key=lambda x: get_datetime(x["date"]), default=None)}


def paginer_historique(sources: dict, limite=LIMITE) -> tuple[dict, dict]:
    """Bornage commun des listes et totaux réels avant découpe. PURE."""
    limite = max(1, min(cint(limite) or LIMITE, LIMITE_MAXIMUM))
    pages = {nom: lignes[:limite] for nom, lignes in sources.items()}
    compteurs = {nom: {"total": len(lignes), "affiches": len(pages[nom]), "has_more": len(lignes) > limite}
                for nom, lignes in sources.items()}
    return pages, {"limite": limite, "maximum": LIMITE_MAXIMUM, "sources": compteurs,
                   "has_more": any(c["has_more"] for c in compteurs.values())}


def lire_atelier(client: str) -> dict:
    from customization_app.historique_atelier import get_atelier

    return get_atelier(client)


def integrer_atelier(atelier: dict, a_venir: list, passees: list) -> tuple[dict, list, list]:
    """Relier les interventions au dossier, puis fusionner les jalons attribués à une seule tâche.

    La date de rendez-vous reste `date`. Seul un jalon réellement enregistré peut fournir
    `date_historique`. Une tâche et son rapport ne sont jamais recréés dans la chronologie.
    """
    atelier = dict(atelier or {})
    liens = atelier.get("taches") or {}
    futurs, anciens = [dict(t) for t in a_venir], [dict(t) for t in passees]
    for t in futurs + anciens:
        dossiers = sorted({l["dossier"] for l in liens.get(t["name"], []) if l.get("dossier")})
        if dossiers:
            t["atelier_dossiers"] = dossiers
    par_nom = {t["name"]: t for t in anciens}
    evenements = []
    for e in atelier.get("evenements") or []:
        t = par_nom.get(e.get("tache"))
        if (t and t.get("status") == "Completed" and e.get("date")
                and e.get("dossier") in t.get("atelier_dossiers", []) and not t.get("atelier_evenement")):
            t["atelier_evenement"] = dict(e)
            t["date_historique"] = e["date"]
        else:
            evenements.append(e)
    atelier["evenements"] = evenements
    anciens.sort(key=lambda t: str(t.get("date_historique") or t.get("date") or ""), reverse=True)
    return atelier, futurs, anciens


def articles_references(commandes: list, pieces: dict, planning: dict) -> dict:
    """Noms et images principales des références exactes du panneau, lus en une requête.

    Une référence de départ peut être une machine ou un pack : elle n'est jamais remplacée
    par une cartouche supposée équivalente. Le détail conserve les sources des pièces regroupées.
    """
    codes = {a.get("code") for c in commandes for a in c.get("articles") or [] if a.get("code")}
    for collection in ("pieces", "detail"):
        codes.update(p["article_depart"] for p in pieces.get(collection) or [] if p.get("article_depart"))
    codes.update(m["item_code"] for e in planning.get("echeanciers") or []
                 for m in e.get("machines") or [] if m.get("item_code"))
    if not codes:
        return {}
    references = {code: {"code": code, "nom": code, "image": ""} for code in sorted(codes)}
    for article in frappe.get_all("Item", filters={"name": ["in", sorted(codes)]},
                                  fields=["name", "item_name", "image"], limit_page_length=0):
        references[article.name] = {"code": article.name, "nom": article.item_name or article.name,
                                    "image": article.image or ""}
    return references


def _liens_entretien(machines: set) -> dict:
    """Lecture du catalogue, avec sa résolution des variantes et des incompatibilités."""
    try:
        from aquaworld_catalogue.liens import liens_de
    except ImportError:
        return {}
    if not frappe.db.table_exists("Lien Article"):
        return {}
    resultats = {}
    for code in sorted(machines):
        try:
            resultats[code] = liens_de(code, types=["Accessoire", "Consommable", "Pièce de rechange", "Incompatible"])
        except frappe.DoesNotExistError:
            continue
    return resultats


def _articles_entretien_famille(cles: set) -> dict:
    from customization_app.entretien_articles import articles_par_famille

    return articles_par_famille(cles)


def propositions_entretien(pieces: dict, planning: dict) -> tuple[dict, dict]:
    """Articles réels d'entretien, avec le niveau de preuve de chaque proposition.

    Les liens validés priment, puis les références réellement achetées ou emballées.
    Les familles complètent les références manquantes sans affirmer leur compatibilité.
    Une membrane ne devient jamais une proposition sur son seul âge.
    """
    lignes = pieces.get("pieces") or []
    if not lignes:
        return {}, {}
    details = pieces.get("detail") or lignes
    machines_planifiees = {m["item_code"] for e in planning.get("echeanciers") or [] if not e.get("annule")
                          for m in e.get("machines") or [] if m.get("item_code")}
    sources = {p["article_depart"] for p in list(lignes) + list(details) if p.get("article_depart")}
    sources.update(code for p in list(lignes) + list(details) for code in p.get("articles_reference") or [])
    codes = sources | machines_planifiees
    champs = ["name", "item_name", "item_group", "disabled", "has_variants", "image"]
    infos = {a.name: a for a in frappe.get_all("Item", filters={"name": ["in", sorted(codes)]},
                                             fields=champs, limit_page_length=0)} if codes else {}
    machines = {code for code, a in infos.items()
                if code in machines_planifiees or PC.machine_de_la_ligne(code, a.item_group, [])}
    liens = _liens_entretien(machines) if machines else {}
    candidats = {l["article"] for resultat in liens.values() for l in resultat.get("liens") or []
                 if l.get("article") and l.get("type") != "Incompatible"}
    manquants = candidats - set(infos)
    if manquants:
        infos.update({a.name: a for a in frappe.get_all("Item", filters={"name": ["in", sorted(manquants)]},
                                                       fields=champs, limit_page_length=0)})
    besoins_familles = {cle for p in lignes for cle in (p.get("membres") or (p.get("cle") or "").split("+"))
                       if cle and cle != "membrane"}
    familles = _articles_entretien_famille(besoins_familles) if besoins_familles else {}
    infos.update(familles)

    def couverture(code, besoin):
        article = infos.get(code)
        if not article or article.disabled or article.has_variants:
            return set()
        cles = PC.pieces_de_l_article(code, article.item_group)
        return cles if cles and cles <= besoin else set()

    propositions, photos = {}, {}
    for ligne in lignes:
        cle = ligne.get("cle") or ""
        besoin = set(ligne.get("membres") or cle.split("+")) - {""}
        if "membrane" in besoin and not (ligne.get("remplacement_autorise") is True
                                         and PC.remplacement_membrane_autorise(ligne.get("mesure_ppm"))):
            propositions[cle] = {"articles": [], "message": ligne.get("message") or
                                "Contrôler le PPM de l’eau produite. Remplacement à proposer uniquement au-dessus de 200 ppm."}
            continue
        detail = [d for d in details if d.get("cle") in besoin]
        if not detail:
            detail = [ligne]
        machines_sources = {d["article_depart"] for d in detail if d.get("article_depart") in machines}
        machines_sources = machines_sources or (machines_planifiees & machines) or machines
        retenus, interdits = {}, set()
        for machine in sorted(machines_sources):
            for lien in (liens.get(machine) or {}).get("liens") or []:
                code = lien.get("article")
                if lien.get("type") == "Incompatible":
                    interdits.add(code)
                    continue
                if lien.get("type") not in ("Accessoire", "Consommable", "Pièce de rechange"):
                    continue
                # Sur un modèle, un lien valable pour certaines variantes ne choisit pas celle du client.
                if not lien.get("toutes_les_variantes"):
                    continue
                couvre = couverture(code, besoin)
                if not couvre:
                    continue
                proposition = retenus.setdefault(code, {"code": code, "source": "catalogue", "pieces": sorted(couvre),
                                                       "machines": [], "compatibilite": "validee"})
                if machine not in proposition["machines"]:
                    proposition["machines"].append(machine)
        # Un pack qui couvre le besoin évite de présenter aussi ses composants comme achats supplémentaires.
        complets = {code: p for code, p in retenus.items() if set(p["pieces"]) == besoin}
        if complets:
            retenus = complets
        couvertes = {c for p in retenus.values() for c in p["pieces"]}
        for d in detail:
            references = list(d.get("articles_reference") or [])
            if d.get("origine") == "achat" and d.get("article_depart"):
                references.insert(0, d["article_depart"])
            for code in dict.fromkeys(references):
                couvre = couverture(code, besoin)
                if code in interdits or not (couvre - couvertes):
                    continue
                libelle = "Déjà acheté — compatibilité à confirmer" if code == d.get("article_depart") else (
                    "Composant du pack acheté — montage à vérifier" if d.get("origine") == "achat"
                    else "Composant de l’équipement vendu — montage à vérifier")
                retenus.setdefault(code, {"code": code, "source": "achat", "pieces": sorted(couvre), "machines": [],
                                          "compatibilite": "a_confirmer", "libelle": libelle})
        couvertes = {c for p in retenus.values() for c in p["pieces"]}
        manquantes = besoin - couvertes
        # Ne pas transformer un T33 standard en BIG simplement parce que la famille est identique.
        references_connues = {d.get("article_depart") for d in detail}
        references_connues.update(code for d in detail for code in d.get("articles_reference") or [])
        formats_t33 = {"big" if code.upper().startswith("F-T33-C-B") else "standard"
                       for code in references_connues if code and code.upper().startswith("F-T33-C")}
        formats_t33 = formats_t33 or {"standard"}
        formats_prefiltres = {"big" if code.upper().startswith("C-10'B-") else "standard"
                             for code in references_connues if code and code.upper().startswith(("C-10'-", "C-10'B-", "QF-10'-"))}
        formats_prefiltres = formats_prefiltres or {"standard"}
        options = {}
        for code in sorted(familles):
            couvre = couverture(code, manquantes)
            if code in interdits or not couvre:
                continue
            if "t33" in couvre and ("big" if code.upper().startswith("F-T33-C-B") else "standard") not in formats_t33:
                continue
            if couvre & {"pp", "udf", "cto"} and ("big" if code.upper().startswith("C-10'B-") else "standard") not in formats_prefiltres:
                continue
            options[code] = {"code": code, "source": "famille", "pieces": sorted(couvre), "machines": [],
                             "compatibilite": "a_verifier", "libelle": "Référence catalogue — format et raccordement à vérifier"}
        complets = {code: p for code, p in options.items() if set(p["pieces"]) == manquantes}
        retenus.update(complets or options)
        ordre = {"catalogue": 0, "achat": 1, "famille": 2}
        articles = sorted(retenus.values(), key=lambda p: (ordre[p["source"]], p["code"]))
        for p in articles:
            if p["source"] == "catalogue":
                p["libelle"] = "Compatible avec " + ", ".join(p["machines"])
            a = infos[p["code"]]
            photos[a.name] = {"code": a.name, "nom": a.item_name or a.name, "image": a.image or ""}
        couvertes = {c for p in articles for c in p["pieces"]}
        alternatives = any(set(a["pieces"]) & set(b["pieces"])
                           for i, a in enumerate(articles) for b in articles[i + 1:])
        messages = []
        if not articles:
            messages.append("Relever la puissance de la lampe UV pour proposer la bonne référence." if "lampe_uv" in besoin
                            else "Référence à préciser : aucun article actif correspondant à ce besoin n’a été trouvé.")
        else:
            if alternatives:
                messages.append("Plusieurs options : choix à confirmer, ne pas les cumuler pour une même pièce.")
            if any(p["source"] == "achat" for p in articles):
                messages.append("Référence déjà achetée ; compatibilité actuelle à confirmer.")
            if any(p["source"] == "famille" for p in articles):
                messages.append("Vérifier le format et les raccordements sur l’équipement avant de choisir.")
            if couvertes != besoin:
                messages.append("Certaines pièces restent à préciser.")
        propositions[cle] = {"articles": articles, "message": " ".join(messages)}
    return propositions, photos


@frappe.whitelist()
def get_historique(client: str, limite=LIMITE) -> dict:
    _guard(client)
    retours = fiche_retours.lire(client)
    taches = _taches(client)
    a_venir, passees = interventions(taches, limite=None)
    liste_achats = achats(client, limite=None)
    commandes = [c["name"] for c in liste_achats]
    toutes_commandes = frappe.get_all("Sales Order", filters={"customer": client, "docstatus": ["<", 2]}, pluck="name")
    pieces = PC.pour_clients([client]).get(client) or {}
    appels = appels_et_commentaires(client, toutes_commandes or commandes, [t.name for t in taches], limite=None)
    avis = _avis(client)                             # lu ici : la lecture des articles reste la dernière de l'appel
    atelier, a_venir, passees = integrer_atelier(lire_atelier(client), a_venir, passees)
    resume = resume_historique(appels, a_venir, passees)
    suivi = {"interventions": [t for t in passees if t.get("status") in ("Non réalisée", "Open")],
             "appels": [a for a in appels if a.get("genre") == "liste"]}
    sources = {"appels": appels, "interventions": passees, "achats": liste_achats, "retours": retours["retours"],
               "atelier": atelier.get("evenements") or []}
    pages, pagination = paginer_historique(sources, limite)
    atelier["evenements"] = pages["atelier"]
    planning = echeancier(client)
    articles = articles_references(pages["achats"], pieces, planning)
    entretien_propose, photos_proposees = propositions_entretien(pieces, planning)
    articles.update(photos_proposees)
    return {
        "client": entete(client),
        "pieces": pieces,
        "a_venir": a_venir,
        "appels": pages["appels"],
        "interventions": pages["interventions"],
        "echeancier": planning,
        "achats": pages["achats"],
        "retours": pages["retours"],
        "total_retours": retours.get("total"),
        "retours_indisponibles": retours.get("indisponible", False),
        "articles": articles,
        "entretien_propose": entretien_propose,
        "atelier": atelier,
        "bons": _bons(client),
        "avis": avis,
        "resume": resume,
        "suivi": suivi,
        "pagination": pagination,
    }


def _bons(client: str) -> list:
    """🎁 Les bons de réduction du client, utilisés compris (bons_reduction). Ne casse jamais l'historique."""
    try:
        from customization_app import bons_reduction

        return bons_reduction.historique(client)
    except Exception:
        return []


def _avis(client: str) -> list:
    """⭐ Les avis du client après ses entretiens (avis_entretien), « Pas content » et suite donnée compris. Ne casse
    jamais l'historique."""
    try:
        from customization_app import avis_entretien

        return avis_entretien.historique(client)
    except Exception:
        return []


@frappe.whitelist()
def get_pieces_lot(clients) -> dict:
    """{client: {"texte", "pieces", "revendeur"}} pour les cartes d'un écran (une page de liste)."""
    if isinstance(clients, str):
        clients = json.loads(clients) if clients.strip().startswith("[") else [clients]
    if not _autorise():
        frappe.throw(_("Accès non autorisé"), frappe.PermissionError)
    clients = [c for c in clients or [] if c][:300]
    res = PC.pour_clients(clients)
    return {c: {"texte": r["texte"], "revendeur": r["revendeur"],
                "pieces": [p for p in r["pieces"] if p["statut"] in ("retard", "bientot", "controle")]}
            for c, r in res.items()}


@frappe.whitelist(methods=["POST"])
def ajouter_note(client: str, note: str) -> dict:
    """Note d'appel sur la fiche client (commentaire de sa timeline)."""
    _guard(client)
    note = (note or "").strip()
    if len(note) < 2:
        frappe.throw(_("Note vide."))
    c = frappe.get_doc("Customer", client).add_comment("Comment", frappe.utils.escape_html(note))
    return {"name": c.name, "date": str(c.creation), "par": frappe.utils.get_fullname(frappe.session.user)}
