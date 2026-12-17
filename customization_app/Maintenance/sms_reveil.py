"""SMS de réveil (15/10/2026) — pour les clients « À requalifier » restés sans contact.

Après le dernier appel humain (liste Requalification, puis 2e appel), un client « À requalifier » ne recevait plus
jamais rien : 239 clients dans cette impasse au 15/10/2026. Un seul SMS avec le lien de prise de rendez-vous : presque
gratuit, et un client qui change d'avis revient seul. Jamais pour un client « Perdu », « Non » aux SMS, géré par le
partenaire, avec un rendez-vous, ou dont la relance est reportée. Plafond propre par jour, pour ne pas manger le plafond
des relances du matin. Dev : simulé comme toutes les relances.

25/11/2026 : le PREMIER réveil vient `jours_reveil_requalifies` jours après le dernier appel (180 par défaut au lieu de
365) — les 290 « À requalifier » en retard ont eu leur dernier appel en octobre 2026 : à 365 j, aucun réveil avant
octobre 2027 ; à 180 j, dès avril 2027. Les réveils SUIVANTS restent annuels (JOURS_SILENCE entre deux réveils,
relecture du 26/11/2026) : avec le même délai pour les deux, un client sans réponse aurait reçu un SMS tous les 180 j.
Le texte (« cela fait plus d'un an que … n'a pas été entretenu ») parle de l'entretien, pas du contact : il reste vrai
en règle générale, un client n'est « À requalifier » qu'après 3 mois d'échéance sans entretien depuis sa dernière visite
faite (visites semestrielles), et un achat d'entretien le réactive. À 90 j ou moins, relire ce texte (Config Modeles
SMS).

06/12/2026 — LE RÉVEIL PORTE LA REMISE EN SERVICE (son « oui » au rythme des SMS) : au lieu du simple rappel, le client
qui y a droit reçoit le SMS « Remise en service » avec son bon (main d'œuvre offerte si entretien complet : le même
bon que le 3e SMS, relance_bon.offre). Y a droit : client de nos secteurs et de nos gouvernorats, un seul appareil
dont la main d'œuvre tient sous le plafond d'un bon, pas d'entretien payé depuis `retour_mois` mois, remise en service
jamais reçue (`retour_une_fois`), pas de bon en cours, ni pro ni client du partenaire, qui ne doit rien — et les envois
automatiques ont commencé (`date_debut`). Les autres gardent le réveil simple ; les clients « Hors service » et
« Fait lui-même » aussi (hors_service et l'offre du site s'occupent d'eux). Réglage : case « Le SMS de réveil porte la
remise en service » de « Config Bons Reduction ». Sans réponse, le code filtres part 30 jours après (suite_filtres).
`motif_sans_remise` est PURE."""
from __future__ import annotations

from customization_app.Maintenance import contacts
import frappe
from frappe.utils import add_days, cint, getdate, nowdate

from customization_app import modeles_sms, partenaire_clients, relances_config as RC
from customization_app.utils.run_safely import run_safely

JOURS_SILENCE = 365            # règle d'origine (15/10/2026) : un réveil par an au plus (écart minimal entre deux réveils)
JOURS_REVEIL_DEFAUT = 180      # décision du 25/11/2026 : réglage « jours_reveil_requalifies » (1er réveil après l'appel)
REVEIL_PAR_JOUR = 20
ORIGINE_REMISE = "SMS de réveil"   # champ « Liste d'appel » du bon de remise en service porté par le réveil
# Pourquoi un réveil reste un simple rappel, dans l'ordre où les motifs sont attribués.
SANS_REMISE = ("eteint", "pas_commence", "hors_service", "fait_lui_meme", "hors_secteur", "hors_zone", "main_oeuvre_chere",
               "entretien_recent", "deja_remis", "bon_en_cours", "exclu", "paiement")


def log(msg):
    RC.journal("maintenance_sms").info(msg)


def jours_reveil(cfg=None) -> int:
    """Le délai sans contact avant un réveil (réglage `jours_reveil_requalifies`, 180 j tant que le champ n'existe pas).
    0 ou moins = aucun réveil : avec 0, le même client recevrait un SMS chaque matin. PURE avec `cfg`."""
    cfg = RC.config() if cfg is None else cfg
    return cint(cfg.get("jours_reveil_requalifies", JOURS_REVEIL_DEFAUT))


def eligible(statut, envoi_sms, dernier_appel, dernier_reveil, today, jours=JOURS_SILENCE) -> bool:
    """« À requalifier », SMS acceptés, dernier APPEL il y a au moins `jours`, dernier RÉVEIL il y a au moins
    max(`jours`, JOURS_SILENCE). Le réglage avance le premier réveil après l'appel ; il ne fait pas répéter le SMS plus
    d'une fois par an (relecture du 26/11/2026 : avec 180 j pour les deux, un client réveillé le 30/04/2027 l'aurait été
    de nouveau le 27/10/2027, puis le 24/04/2028… — deux SMS par an au lieu d'un). PURE."""
    if statut != "À requalifier" or (envoi_sms or "").strip() == "Non":
        return False
    today, jours = getdate(today), cint(jours)
    if dernier_appel and getdate(dernier_appel) > add_days(today, -jours):
        return False
    if dernier_reveil and getdate(dernier_reveil) > add_days(today, -max(jours, JOURS_SILENCE)):
        return False
    return bool(dernier_appel or dernier_reveil)


def candidats(today, cfg=None, plafond=REVEIL_PAR_JOUR) -> list:
    """[{customer, customer_name, telephones, secteurs, familles}] à réveiller aujourd'hui, les plus anciens d'abord :
    dernier appel il y a au moins jours_reveil(cfg) jours, dernier réveil il y a au moins un an (eligible) ; aucun si
    le réglage vaut 0."""
    cfg = cfg or RC.config()
    jours = jours_reveil(cfg)
    if jours <= 0 or not frappe.db.has_column("Customer", "custom_sms_reveil_le"):
        return []
    rows = frappe.db.sql("""
        select c.name, c.customer_name, c.custom_liste_telephone telephones, c.custom_statut_relance statut, c.custom_envoi_sms envoi_sms,
               c.custom_sms_reveil_le dernier_reveil, c.custom_relance_reportee_au reportee,
               (select max(a.creation) from `tabAppelle Client` a join `tabListe Appelle Entretien` l on l.name = a.parent
                 where a.client = c.name and l.docstatus = 1 and a.a_été_appelé = 1) dernier_appel,
               (select group_concat(distinct ad.custom_secteur separator ', ') from `tabDynamic Link` dl join tabAddress ad on ad.name = dl.parent
                 where dl.parenttype = 'Address' and dl.link_doctype = 'Customer' and dl.link_name = c.name) secteurs
        from tabCustomer c where c.custom_statut_relance = 'À requalifier'""", as_dict=True)
    exclus = set(partenaire_clients.clients_geres()) | RC.clients_avec_rdv(cfg)
    # « Non » à l'entretien (sauf réglage) : pas de réveil non plus — 61 « À requalifier » « Non » acceptant les SMS l'auraient
    # reçu une fois leur délai écoulé (relecture du 26/11/2026 ; le trou existait avant).
    if not cint(cfg.get("relancer_non_interesses")):
        exclus |= set(frappe.get_all("Customer", filters={"custom_intéressé_par_le_service_entretien": "Non"}, pluck="name"))
    out = []
    for r in rows:
        if r.name in exclus or (r.reportee and getdate(r.reportee) > getdate(today)):
            continue
        if not eligible(r.statut, r.envoi_sms, r.dernier_appel, r.dernier_reveil, today, jours):
            continue
        out.append(r)
    out.sort(key=lambda r: str(r.dernier_reveil or r.dernier_appel or ""))
    return out[:plafond]


def appareil_du_client(customer, fams=None) -> str:
    """Le libellé SMS de la famille prioritaire des machines du client (« votre osmoseur domestique »)."""
    from customization_app.Maintenance.update_schedule import get_customer_machine_families
    fams = fams or RC.familles()
    codes = get_customer_machine_families(customer, fams)
    fam = RC.famille_prioritaire(codes, fams) if codes else None
    return RC.libelle_famille(fam, fams) if fam else RC.LIBELLE_FAMILLE_DEFAUT


def message_reveil(modeles, nom_client, appareil, lien_rdv, telephones) -> str:
    """Le texte, assemblé depuis le réglage « Config Modeles SMS ». PURE."""
    suite = modeles_sms.rendre(modeles["relance_rdv_en_ligne" if lien_rdv else "relance_sans_lien"],
                               {"lien_rdv": lien_rdv, "telephones": telephones})
    return modeles_sms.rendre(modeles["sms_reveil"], {"nom_client": nom_client, "appareil": appareil, "suite": suite,
                                                      "signature": modeles["signature"]})


def motif_sans_remise(actif, commence, badge, en_secteur, hors_zone, sous_plafond, sans_entretien, deja_remis,
                      bon_en_cours, exclu, paiement_ok=True) -> str | None:
    """Pourquoi ce réveil ne porte PAS la remise en service (un des SANS_REMISE) — None : il la porte. PURE.
    `badge` : badge Entretien de la fiche ; `sans_entretien` : aucun entretien payé depuis `retour_mois` mois."""
    from customization_app import badges_client as BC

    if not actif:
        return "eteint"
    if not commence:
        return "pas_commence"
    if badge == BC.HORS:
        return "hors_service"                # hors_service lui a écrit, ou va le faire : une seule offre
    if badge == BC.FAIT_SEUL:
        return "fait_lui_meme"               # il change ses cartouches seul : pas de technicien
    if not en_secteur:
        return "hors_secteur"
    if hors_zone:
        return "hors_zone"
    if not sous_plafond:
        return "main_oeuvre_chere"
    if not sans_entretien:
        return "entretien_recent"
    if deja_remis:
        return "deja_remis"
    if bon_en_cours:
        return "bon_en_cours"
    if exclu:
        return "exclu"
    if not paiement_ok:
        return "paiement"
    return None


def remises_du_reveil(liste: list, today, cfg_bons: dict | None = None) -> dict:
    """{client: {"appareil": texte du SMS}} pour ceux dont le réveil porte la remise en service, {client: motif}
    (un des SANS_REMISE) pour les autres. `liste` : les candidats du jour (20 au plus : le contrôle de paiement,
    le plus coûteux, se fait client par client)."""
    from customization_app import bon_fidelite as BF
    from customization_app import bons_reduction as B
    from customization_app import fiabilite_paiement as FP
    from customization_app import hors_service as HS
    from customization_app import relance_bon as RB

    cfg = cfg_bons or B.reglages()
    noms = [c.name for c in liste]
    actif, commence = bool(cint(cfg.get("reveil_remise"))), not B.pas_commence(cfg, today)
    if not noms or not actif or not commence:
        return {n: ("eteint" if not actif else "pas_commence") for n in noms}
    fiches = RB._fiches(noms)
    appareils = HS._appareils(noms, RC.config().get("familles") or RC.familles())
    badges = {}
    if frappe.get_meta("Customer").has_field("custom_badge_entretien"):
        badges = dict(frappe.get_all("Customer", filters={"name": ["in", noms]}, fields=["name", "custom_badge_entretien"],
                                     as_list=True))
    payes = RB._entretiens_payes(noms)
    deja_remis = RB._deja_remis_en_service() if cint(cfg.get("retour_une_fois")) else set()
    en_cours = set(frappe.get_all(B.DOCTYPE, filters={"client": ["in", noms], "statut": B.EMIS, "valable_jusquau": [">=", today]},
                                  pluck="client"))
    zone, retour_mois = BF.zone(cfg), cint(cfg.get("retour_mois")) or 12
    out = {}
    for n in noms:
        f = fiches.get(n)
        appareil, sous_plafond = appareils.get(n) or ("", False)
        motif = motif_sans_remise(
            True, True, badges.get(n) or "", bool(f and RB.dans_nos_secteurs(f.secteurs)),
            bool(f and RB.hors_de_la_zone(f.gouvernorats, zone)), sous_plafond,
            RB.segment_du_client(payes.get(n), today, retour_mois) in RB.SEGMENTS_AVEC_BON,
            n in deja_remis, n in en_cours, bool(B._client_exclu(n, cfg)))
        if not motif and FP.etat(n, cfg)["niveau"] != FP.OK:
            motif = "paiement"
        out[n] = motif or {"appareil": appareil}
    return out


def envoyer_reveils(dry_run: bool = False) -> dict:
    from customization_app.Maintenance.relance_maintenance_sms import (
        _format_phones_for_message, envoyer_sms_winsms, get_relance_config, lien_rdv_pour_client, simulation_envois, traiter_numero_tel)

    today, cfg, fams = nowdate(), RC.config(), RC.familles()
    jours = jours_reveil(cfg)
    modeles = modeles_sms.textes()
    _site, phones = get_relance_config()
    telephones = _format_phones_for_message(phones or [])
    simulation = simulation_envois()
    resume = {"candidats": 0, "envoyes": 0, "sans_numero": 0, "echecs": 0, "simules": simulation, "remises": 0}
    occupes = contacts.occupes(today, pour_sms=True)
    liste = [c for c in candidats(today, cfg) if c.name not in occupes]
    cfg_bons, remises = None, {}
    try:                                             # la remise en service ne doit jamais empêcher le réveil de partir
        from customization_app import bons_reduction as B
        from customization_app import relance_bon as RB

        cfg_bons = B.reglages()
        remises = remises_du_reveil(liste, today, cfg_bons)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "SMS réveil — remise en service")
    apercu = []
    for c in liste:
        resume["candidats"] += 1
        numeros = traiter_numero_tel(c.telephones)
        if not numeros:
            resume["sans_numero"] += 1
            continue
        nom, lien = c.customer_name or c.name, lien_rdv_pour_client(c.name, c.secteurs)
        offre = remises.get(c.name)
        if isinstance(offre, dict):                  # le réveil porte la remise en service
            if dry_run:
                o = RB.offre(cfg_bons)
                texte = RB.texte_sms(modeles, RB.AVEC, o["type"], nom, offre["appareil"], o["montant"],
                                     add_days(today, cint(cfg_bons.get("validite_appel_jours")) or 30), "AWXXXXX", lien,
                                     telephones, complet=o["complet"])
                log(f"[REVEIL dry, remise en service] {c.name} -> {numeros[0]} : {texte[:90]!r}")
                apercu.append({"client": c.name, "nom": nom, "remise": True, "motif": None, "sms": texte})
                continue
            from customization_app import hors_service as HS

            r = HS._envoyer_remises(
                [{"client": c.name, "nom": nom, "numero": numeros[0], "appareil": offre["appareil"],
                  "secteurs": c.secteurs or "", "reponse": "",
                  "note": "Remise en service offerte par le SMS de réveil (client « À requalifier », aucun contact "
                          "depuis au moins %d j)." % jours}],
                cfg_bons, today, origine=ORIGINE_REMISE, titre="SMS de réveil, remise en service")
            if not r["bons"]:
                resume["echecs"] += 1
                continue
            texte = r["faits"][0]["sms"]
            resume["remises"] += 1
        else:
            texte = message_reveil(modeles, nom, appareil_du_client(c.name, fams), lien, telephones)
            if dry_run:
                log(f"[REVEIL dry] {c.name} -> {numeros[0]} : {texte[:90]!r}")
                apercu.append({"client": c.name, "nom": nom, "remise": False, "motif": offre, "sms": texte})
                continue
            if not contacts.disponible_sous_verrou(c.name, today):
                continue
            ok = False
            if simulation:
                ok = True
                log(f"[SIMULÉ dev] SMS réveil -> {numeros[0]} ({c.name})")
            else:
                try:
                    ok = (envoyer_sms_winsms(numeros[0], texte).json() or {}).get("message") == "Successfully Send"
                except Exception:
                    frappe.log_error(frappe.get_traceback(), f"SMS réveil {c.name}")
            if not ok:
                resume["echecs"] += 1
                continue
            contacts.noter(c.name, today)
        frappe.db.set_value("Customer", c.name, "custom_sms_reveil_le", today)
        frappe.get_doc({"doctype": "Comment", "comment_type": "Info", "reference_doctype": "Customer", "reference_name": c.name,
                        "content": texte_trace(today, jours, texte)}).insert(ignore_permissions=True)
        if isinstance(offre, dict):
            frappe.db.commit()                       # le bon est déjà enregistré : la date du réveil ne doit pas se perdre
        resume["envoyes"] += 1
    log("[REVEIL SUMMARY] %s (délai %d j)" % (resume, jours))
    if dry_run:
        return dict(resume, apercu=apercu)
    _noter_entonnoir(resume, jours)
    return resume


def texte_trace(today, jours, texte) -> str:
    """Le commentaire de la fiche client (il disait « un an sans contact » quel que soit le délai). PURE."""
    return "📨 SMS de réveil envoyé le %s (aucun contact depuis au moins %d j) : %s" % (getdate(today).strftime("%d/%m/%Y"), cint(jours), texte)


def compteurs_entonnoir(resume, jours) -> dict:
    """Ce que l'entonnoir garde d'un passage. Les vrais compteurs sont des nombres (l'entonnoir les additionne d'un
    passage à l'autre le même jour) ; le délai et le mode sont du TEXTE, qu'il remplace (relecture du 26/11/2026 : en
    nombres, un passage à 10:05 et un à la main affichaient « jours = 360, simules = 2 »). PURE."""
    out = {"candidats": cint(resume.get("candidats")), "envoyes": cint(resume.get("envoyes")),
           "sans_numero": cint(resume.get("sans_numero")), "echecs": cint(resume.get("echecs")),
           "delai": "%d j" % cint(jours), "mode": "simulé" if resume.get("simules") else "réel"}
    if cint(resume.get("remises")):                  # réveils qui portaient la remise en service (06/12/2026)
        out["remises"] = cint(resume.get("remises"))
    return out


def _noter_entonnoir(resume, jours):
    """Les compteurs du jour dans l'entonnoir des relances (module du lot « entonnoir », peut ne pas encore exister)."""
    try:
        from customization_app.entonnoir_relances import noter
        noter("reveil", compteurs_entonnoir(resume, jours))
    except Exception:
        pass


def run_cron():
    return run_safely("Cron - SMS de réveil", envoyer_reveils)


@frappe.whitelist()
def apercu():
    """Qui serait réveillé au prochain passage, avec ou sans remise en service, et le SMS — sans rien écrire (page
    « Bilan des bons »)."""
    frappe.only_for(("System Manager", "Relances"))
    from customization_app import bons_reduction as B

    cfg = B.reglages()
    r = envoyer_reveils(dry_run=True)
    lignes = r.get("apercu") or []
    motifs = {}
    for l in lignes:
        if l["motif"]:
            motifs[l["motif"]] = motifs.get(l["motif"], 0) + 1
    return {"actif": bool(cint(cfg.get("reveil_remise"))), "attente": B.pas_commence(cfg, nowdate()),
            "jours": jours_reveil(), "par_jour": REVEIL_PAR_JOUR, "candidats": r["candidats"],
            "avec_remise": sum(1 for l in lignes if l["remise"]), "sans_remise": motifs,
            "exemples": [{"nom": l["nom"], "remise": l["remise"], "sms": l["sms"]} for l in lignes[:6]]}
