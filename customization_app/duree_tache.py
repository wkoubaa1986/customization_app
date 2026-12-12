"""Durée d'une intervention selon la MACHINE (demande du 08/12/2026).

« Est-ce que dans les tâches je peux détecter si une installation est industrielle, commerciale, bi-osmose, domestique,
porte-filtre ou adoucisseur, pour allouer des temps différents automatiquement ? » — ses durées remplies le 08/12/2026
(installation / entretien / réparation par machine), réglables dans « Regles Installation » > Durées des interventions.

D'où vient la machine :
- INSTALLATION : les articles de la commande liée à la tâche ; sans commande, le dernier devis du client (les
  installations commerciales / industrielles sont planifiées sur devis, la commande vient après) ;
- ENTRETIEN / RÉPARATION : l'historique des commandes du client — la machine qui donne la main d'œuvre
  (entretien_propose : industriel > commercial > domestique > adoucisseur…), la plus longue à égalité.

Plusieurs machines dans une installation : la plus longue entière, chaque autre pour une PART de son temps (25 % :
le GPS mesure 92 min pour deux osmoseurs domestiques contre 74 pour un seul — trajet, coupure d'eau, essais ne se
refont pas). 420 min et plus = la journée entière ; au-delà, le bureau est prévenu de couper en deux tâches.

La durée est posée à la CRÉATION de la tâche, puis refaite quand sa commande, son client ou son type change — tant
que personne n'a retouché la durée (comparée à `duree_auto`, la dernière posée ici).

Les fonctions du haut sont pures (tests/test_duree_tache.py)."""
from __future__ import annotations

import datetime
import math
from fnmatch import fnmatchcase

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, get_datetime, getdate, nowdate

DOCTYPE_TACHE = "Tache de travail"
SERVICES = {"Installation": "installation", "Entretien": "entretien", "Réparation": "reparation"}
JOURNEE = 420                 # 09:30 → 12:30 + 13:30 → 17:30 : la journée d'un technicien
FIN_JOURNEE = "17:30:00"
PART_DEFAUT = 25.0
JOURS_DEVIS = 180             # un devis plus vieux ne dit plus ce qu'on va installer
CHAMP_AUTO, CHAMP_DETAIL, CHAMP_JOURNEE = "duree_auto", "duree_detail", "toute_la_journée"

# Ses réponses du 08/12/2026 (page « Durées par machine »). L'ORDRE compte : les lignes à motifs d'un groupe avant la
# ligne « tout le groupe ». Classes de prix rappelées : commercial 10" = main d'œuvre domestique, 20" = commerciale.
DEFAUT = (
    ("Osmoseur domestique", ("RO domestique avec pompe", "RO domestique sans pompe", "RO flux direct"), (), 75, 30, 45),
    ("Osmoseur commercial 10\"", ("Appareils commerciaux",), ("AP-SM-5-*",), 90, 45, 75),
    ("Osmoseur commercial 20\"", ("Appareils commerciaux",), (), 180, 105, 120),
    ("Osmoseur industriel gros débit", ("Osmoseurs Industriels",), ("OsI-18000*", "Osl-18000*", "OsI-30000*", "Osl-30000*"),
     420, 240, 360),
    ("Osmoseur industriel", ("Osmoseurs Industriels",), (), 360, 180, 240),
    ("Bi-osmose 10\"", ("Bi-osmose",), ("*-75GPD*",), 120, 60, 90),
    ("Bi-osmose industrielle", ("Bi-osmose",), ("OsI-Bi*",), 420, 240, 360),
    ("Bi-osmose 20\"", ("Bi-osmose",), (), 180, 105, 120),
    ("Mini fontaine osmosée", ("Fontaines",), ("FF-5-Mini*",), 75, 45, 90),
    ("Fontaine commerciale", ("Fontaines",), (), 150, 60, 90),
    ("Adoucisseur monobloc", ("Adoucisseurs Domestiques",), (), 240, 105, 150),
    ("Adoucisseur commercial", ("Adoucisseurs Commerciaux",), (), 240, 105, 150),
    ("Adoucisseur industriel gros", ("Adoucisseurs Industriels",), ("Ad-FRP-2472*", "Ad-FRP-3072*"), 420, 240, 360),
    ("Adoucisseur industriel", ("Adoucisseurs Industriels",), (), 240, 105, 150),
    ("Filtre FRP à vanne automatique", ("Porte-filtres",), ("F-*FRP*-A",), 240, 90, 120),
    ("Filtre FRP à vanne manuelle", ("Porte-filtres",), ("F-*FRP*-M",), 240, 90, 120),
    ("Filtre à disque ou à tamis", ("Porte-filtres",), ("F-D-*", "F-T-*"), 180, 30, 45),
    ("Porte-filtre 10\" double ou triple", ("Porte-filtres",), ("P-F-D-*", "P-F-T-*"), 180, 30, 45),
    ("Porte-filtre 20\" ou BIG", ("Porte-filtres",), ("P-F-20*", "P-F-10'-B*"), 180, 30, 45),
    ("Porte-filtre 5\" ou 10\" simple", ("Porte-filtres",), (), 180, 30, 45),
    ("UV sur osmoseur", ("Filtres UV",), ("F-UV-6*", "F-UV-12*"), 60, 30, 30),
    ("UV toute la maison", ("Filtres UV",), (), 180, 45, 45),
)

# Colonne « RDV en ligne » (12/12/2026) : ce que l'app de rendez-vous accepte, pour le moment. Sa consigne :
# « installation, entretien et réparation domestiques », et « je ne veux pas les adoucisseurs maintenant ».
EN_LIGNE_DEFAUT = (
    "Osmoseur domestique", "Osmoseur commercial 10\"", "Bi-osmose 10\"", "Mini fontaine osmosée",
    "Filtre à disque ou à tamis", "Porte-filtre 10\" double ou triple", "Porte-filtre 20\" ou BIG",
    "Porte-filtre 5\" ou 10\" simple", "UV sur osmoseur",
)


# --------------------------------------------------------------------------- pur

def _lignes_texte(texte) -> tuple:
    if isinstance(texte, (list, tuple)):
        return tuple(str(x).strip() for x in texte if str(x or "").strip())
    return tuple(x.strip() for x in str(texte or "").splitlines() if x.strip())


def ligne(categorie, groupes, motifs, installation, entretien, reparation, en_ligne=None) -> dict:
    """Une ligne de réglage, normalisée. `en_ligne` absent (lignes par défaut) : EN_LIGNE_DEFAUT. PURE."""
    categorie = str(categorie or "").strip()
    return {"categorie": categorie, "groupes": _lignes_texte(groupes), "motifs": _lignes_texte(motifs),
            "installation": cint(installation), "entretien": cint(entretien), "reparation": cint(reparation),
            "en_ligne": categorie in EN_LIGNE_DEFAUT if en_ligne is None else bool(cint(en_ligne))}


def categorie_de(item_code: str, item_group: str | None, lignes: list) -> dict | None:
    """La première ligne dont le groupe contient l'article et dont un motif (s'il y en a) reconnaît son code. PURE."""
    code = str(item_code or "").upper()
    for l in lignes:
        if item_group not in l["groupes"]:
            continue
        if l["motifs"] and not any(fnmatchcase(code, m.upper()) for m in l["motifs"]):
            continue
        return l
    return None


def arrondir(minutes: float, pas: int = 5) -> int:
    return int(math.ceil(round(flt(minutes), 6) / pas) * pas) if minutes else 0


def texte_duree(minutes: int) -> str:
    """75 → « 1 h 15 », 30 → « 30 min », 420 → « 7 h ». PURE."""
    m = cint(minutes)
    if m < 60:
        return "%d min" % m
    h, r = divmod(m, 60)
    return "%d h %02d" % (h, r) if r else "%d h" % h


def duree_installation(unites: list, part: float, journee: int = JOURNEE) -> dict | None:
    """`unites` [(catégorie, minutes)] — une par MACHINE (quantités dépliées). La plus longue entière, chaque autre pour
    `part` % de son temps, arrondi aux 5 minutes. → {minutes, journee, depasse, detail} ou None. PURE."""
    unites = sorted([(c, cint(m)) for c, m in unites if cint(m) > 0], key=lambda u: -u[1])
    if not unites:
        return None
    (cat0, base), autres = unites[0], unites[1:]
    brut = base + sum(m for _, m in autres) * flt(part) / 100.0
    total = arrondir(brut)
    detail = "%s : %s" % (cat0, texte_duree(base))
    if autres:
        par_cat = {}
        for c, m in autres:
            n, s = par_cat.get(c, (0, 0))
            par_cat[c] = (n + 1, s + m)
        morceaux = ["%s%s" % (c, " × %d" % n if n > 1 else "") for c, (n, s) in par_cat.items()]
        detail += " + %s %% de %s (%s) = %s" % (
            ("%g" % flt(part)).replace(".", ","), " + ".join(morceaux), texte_duree(sum(m for _, m in autres)),
            texte_duree(total))
    return {"minutes": min(total, journee), "journee": total >= journee, "depasse": total > journee,
            "total": total, "detail": detail}


def choisir_machine(candidats: list, priorite: tuple) -> tuple | None:
    """`candidats` [(code machine, catégorie, minutes)] : la machine qui donne la main d'œuvre (ordre `priorite`),
    la plus longue à égalité. PURE."""
    rang = {c: i for i, c in enumerate(priorite)}
    valables = [c for c in candidats if cint(c[2]) > 0]
    if not valables:
        return None
    return min(valables, key=lambda c: (rang.get(c[0], len(priorite)), -cint(c[2])))


def minutes_entre(debut, fin) -> int | None:
    if not debut or not fin:
        return None
    return int(round((get_datetime(fin) - get_datetime(debut)).total_seconds() / 60.0))


def duree_actuelle(starts_on, ends_on, journee_entiere) -> int | None:
    """La durée posée sur la tâche ; une tâche « toute la journée » vaut JOURNEE. PURE."""
    return JOURNEE if cint(journee_entiere) else minutes_entre(starts_on, ends_on)


# --------------------------------------------------------------------------- réglage

def reglage() -> dict:
    """{lignes, part} depuis « Regles Installation » ; table vide = les durées du 08/12/2026."""
    lignes, part = [], PART_DEFAUT
    try:
        doc = frappe.get_cached_doc("Regles Installation")
        lignes = [ligne(r.categorie, r.groupes, r.motifs, r.installation, r.entretien, r.reparation,
                        r.get("en_ligne") or 0)
                  for r in (doc.get("durees") or []) if r.categorie]
        if doc.get("part_machine_en_plus") is not None and str(doc.get("part_machine_en_plus")) != "":
            part = flt(doc.get("part_machine_en_plus"))
    except Exception:
        pass
    return {"lignes": lignes or [ligne(*d) for d in DEFAUT], "part": part}


def poser_defauts():
    """Une fois (patch / after_migrate) : la table des durées remplie avec ses réponses, si elle est vide."""
    if not frappe.db.exists("DocType", "Regles Installation Duree"):
        return
    if frappe.db.count("Regles Installation Duree", {"parent": "Regles Installation", "parentfield": "durees"}):
        return
    doc = frappe.get_single("Regles Installation")
    for d in DEFAUT:
        l = ligne(*d)
        doc.append("durees", {"categorie": l["categorie"], "groupes": "\n".join(l["groupes"]),
                              "motifs": "\n".join(l["motifs"]), "installation": l["installation"],
                              "entretien": l["entretien"], "reparation": l["reparation"],
                              "en_ligne": int(l["en_ligne"])})
    if doc.get("part_machine_en_plus") in (None, ""):
        doc.part_machine_en_plus = PART_DEFAUT
    doc.flags.ignore_permissions = True
    doc.flags.ignore_mandatory = True
    doc.save()


# --------------------------------------------------------------------------- machines

def _machines(articles: list, regles_ic: dict, lignes: list) -> list:
    """[(item_code, item_group, classe, qté)] → [(code machine, ligne de durée, qté)] : les seules machines (une pièce,
    un service, « Pas une machine » ne comptent pas)."""
    from customization_app import installation_commande as IC

    out = []
    for code, groupe, classe, qte in articles:
        machine = IC.code_machine(groupe, classe, regles_ic["groupes"])
        if not machine:
            continue
        l = categorie_de(code, groupe, lignes)
        if l:
            out.append((machine, l, flt(qte) or 1))
    return out


def _articles(doctype_ligne: str, parents) -> list:
    parents = tuple(p for p in parents if p)
    if not parents:
        return []
    return [(r.item_code, r.item_group, r.classe, r.qty) for r in frappe.db.sql(f"""
        SELECT l.item_code, IFNULL(l.item_group, i.item_group) AS item_group, i.custom_main_oeuvre_comme AS classe, l.qty
        FROM `tab{doctype_ligne}` l JOIN `tabItem` i ON i.name = l.item_code
        WHERE l.parent IN %s
    """, (parents,), as_dict=True)]


def _dernier_devis(client: str) -> str | None:
    if not client:
        return None
    return frappe.db.get_value("Quotation", {"quotation_to": "Customer", "party_name": client, "docstatus": ["<", 2],
                                             "transaction_date": [">=", add_days(nowdate(), -JOURS_DEVIS)]},
                               "name", order_by="transaction_date desc, modified desc")


def _commandes_du_client(client: str) -> list:
    if not client:
        return []
    return frappe.get_all("Sales Order", filters={"customer": client, "docstatus": 1}, pluck="name")


def calculer(type_intervention: str | None, client: str | None, commande: str | None = None) -> dict | None:
    """La durée selon la machine → {minutes, journee, depasse, detail, source} ; None si aucune machine connue
    (la durée du type s'applique alors)."""
    from customization_app import entretien_propose as EP
    from customization_app import installation_commande as IC

    service = SERVICES.get(type_intervention or "")
    if not service:
        return None
    reg, regles_ic = reglage(), IC.regles()
    if service == "installation":
        source, articles = None, []
        if commande:
            articles, source = _articles("Sales Order Item", [commande]), _("commande {0}").format(commande)
        machines = _machines(articles, regles_ic, reg["lignes"])
        if not machines:
            devis = _dernier_devis(client)
            if devis:
                machines = _machines(_articles("Quotation Item", [devis]), regles_ic, reg["lignes"])
                source = _("devis {0}").format(devis)
        unites = [(l["categorie"], l["installation"]) for _m, l, q in machines for _i in range(max(1, int(round(q))))]
        r = duree_installation(unites, reg["part"])
        if r:
            r["detail"] = "%s — %s" % (r["detail"], source)
            r["source"] = source
            r["categories"] = sorted({l["categorie"] for _m, l, _q in machines})
        return r
    machines = _machines(_articles("Sales Order Item", _commandes_du_client(client)), regles_ic, reg["lignes"])
    choix = choisir_machine([(m, l["categorie"], l[service]) for m, l, _q in machines], EP.PRIORITE_MACHINES)
    if not choix:
        return None
    minutes = arrondir(choix[2])
    return {"minutes": min(minutes, JOURNEE), "journee": minutes >= JOURNEE, "depasse": minutes > JOURNEE,
            "total": minutes, "source": _("machine du client"), "categories": [choix[1]],
            "detail": _("{0} : {1} ({2})").format(choix[1], texte_duree(minutes), _("machine du client"))}


def machine_pour_rdv(client: str | None, type_intervention: str | None, commande: str | None = None) -> dict:
    """Ce que le portail /rdv doit savoir de la machine : {minutes, categories}. `minutes` None = aucune machine
    connue (la durée du type) ; `categories` : les lignes de « Durées des interventions » en jeu (toutes celles de la
    commande pour une installation, la machine retenue pour un entretien ou une réparation) — le réglage « Machines
    réservables en ligne » s'y applique. Ne lève jamais."""
    try:
        r = calculer(type_intervention, client, commande)
    except Exception:
        return {"minutes": None, "categories": []}
    if not r:
        return {"minutes": None, "categories": []}
    return {"minutes": cint(r["minutes"]) or None, "categories": list(r.get("categories") or [])}


def pour_rdv(client: str | None, type_intervention: str | None, commande: str | None = None) -> int | None:
    """La durée que le portail /rdv réserve : TOUJOURS celle de la machine quand elle est connue (sa consigne du
    12/12/2026 : « j'ai défini des temps de main d'œuvre, ils sont prioritaires dans la prise des rendez-vous »).
    Avant, une machine de plus de 4 h retombait en silence sur la durée du type : 75 min réservées pour une
    intervention de 6 h. C'est au portail de dire qu'elle ne tient pas dans une demi-journée
    (`portail_rdv_planning.plus_longue_fenetre`). None = aucune machine connue : la durée du type.
    Ne lève jamais : un réglage cassé ne bloque pas une réservation."""
    try:
        r = calculer(type_intervention, client, commande)
    except Exception:
        return None
    return cint(r["minutes"]) or None if r else None


# --------------------------------------------------------------------------- tâche

def _appliquer(doc, r: dict):
    debut = get_datetime(doc.starts_on)
    if r["journee"]:
        doc.set(CHAMP_JOURNEE, 1)
        doc.ends_on = get_datetime("%s %s" % (debut.date(), FIN_JOURNEE))
        if doc.ends_on <= debut:
            doc.ends_on = debut + datetime.timedelta(hours=1)
        doc.set(CHAMP_AUTO, JOURNEE)
    else:
        if cint(doc.get(CHAMP_JOURNEE)) and cint(doc.get(CHAMP_AUTO)) == JOURNEE:
            doc.set(CHAMP_JOURNEE, 0)          # c'était notre journée entière : la nouvelle machine est plus courte
        doc.ends_on = debut + datetime.timedelta(minutes=r["minutes"])
        doc.set(CHAMP_AUTO, r["minutes"])
        fin_jour = get_datetime("%s %s" % (debut.date(), FIN_JOURNEE))
        if debut < fin_jour < doc.ends_on and r["minutes"] > 60:
            # on prévient, on ne déplace pas : c'est au bureau de choisir l'heure
            frappe.msgprint(_("Cette intervention dure {0} ({1}) : commencée à {2}, elle finit à {3}, après {4}. "
                              "Avancez l'heure ou coupez-la en deux tâches.").format(
                                texte_duree(r["minutes"]), r["detail"], debut.strftime("%H:%M"),
                                get_datetime(doc.ends_on).strftime("%H:%M"), FIN_JOURNEE[:5]),
                            title=_("Finit après la journée"), indicator="orange")
    detail = r["detail"]
    if r.get("depasse"):
        detail += _(" — environ {0} : plus d'une journée, à couper en deux tâches").format(texte_duree(r["total"]))
        frappe.msgprint(_("Cette installation demande environ {0} ({1}) : plus d'une journée. Coupez-la en deux tâches, "
                          "une par jour.").format(texte_duree(r["total"]), r["detail"]),
                        title=_("Plus d'une journée"), indicator="orange")
    doc.set(CHAMP_DETAIL, detail)


def poser(doc) -> bool:
    """Appelé avant l'enregistrement d'une tâche. À la création : la durée de la machine. Ensuite : refaite si la
    commande, le client ou le type a changé ET que la durée est encore celle posée ici. → True si posée."""
    if doc.flags.get("duree_fixee") or not doc.get("starts_on") or not frappe.get_meta(DOCTYPE_TACHE).has_field(CHAMP_AUTO):
        return False
    type_i = doc.get("custom_type_dintervention")
    if type_i not in SERVICES:
        return False
    if doc.is_new() and cint(doc.get(CHAMP_JOURNEE)):
        return False                           # une journée entière voulue (installation hors zone…) : on la garde
    if not doc.is_new():
        avant = doc.get_doc_before_save()
        if not avant or all(avant.get(f) == doc.get(f) for f in ("commande_client", "custom_client", "custom_type_dintervention")):
            return False
        if not cint(doc.get(CHAMP_AUTO)) or duree_actuelle(doc.starts_on, doc.ends_on, doc.get(CHAMP_JOURNEE)) != cint(doc.get(CHAMP_AUTO)):
            return False                       # retouchée à la main (ou jamais posée ici) : on n'y touche pas
    try:
        r = calculer(type_i, doc.get("custom_client"), doc.get("commande_client"))
    except Exception:
        frappe.log_error(title="Durée de la tâche selon la machine")
        return False
    if not r:
        return False
    _appliquer(doc, r)
    return True
