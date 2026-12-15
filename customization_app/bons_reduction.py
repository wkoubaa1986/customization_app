"""Bons de réduction (04/12/2026) — fidélisation : excuse pour un retard, relance d’entretien, fidélité, avis…

UN OBJET : le DocType « Bon de reduction » (un code, un client, un motif, un montant en DINARS ou « main d’œuvre
offerte », une date limite, utilisable UNE fois). ERPNext décide qui reçoit quoi ; la commande l'applique.

OÙ IL S'APPLIQUE : sur les lignes de MAIN D’ŒUVRE D’ENTRETIEN (articles « M-E-… ») de la commande du client, jamais
plus que cette main d’œuvre. La ligne reste sur la commande, même à 0 : c'est elle qui solde la visite de l'échéancier.
Le prix de la LIGNE est baissé (remise de ligne) — pas la remise globale de la commande, que la ristourne des clients
pros possède (booking_ristourne l'efface ou la compte comme ristourne), et pas une règle de prix, que la règle des prix
de main d’œuvre refuse (prix_services).

AUTOMATIQUE : une NOUVELLE commande avec de la main d’œuvre d’entretien, pour un client qui a un bon valide, le
reçoit toute seule (commande du technicien comprise : son aperçu montre déjà le total réduit). Personne n'a à s'en
souvenir. Retiré à la main d'un brouillon, il n'est pas remis.

USAGE : le bon passe « Utilisé » à la VALIDATION de la commande, et redevient « Émis » si elle est annulée.

Fonctions PURES (testées sans base) : `nouveau_code`, `repartir`, `raison_invalide`, `texte_reduction`.
"""
from __future__ import annotations

import json
import random

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, formatdate, getdate, now_datetime, nowdate

from customization_app import majoration_carte

DOCTYPE = "Bon de reduction"
CONFIG = "Config Bons Reduction"
CHAMP_BON = "custom_bon_de_reduction"
CHAMP_MONTANT = "custom_bon_montant"

MONTANT_FIXE = "Montant fixe"
MO_OFFERTE = "Main d’œuvre offerte"
# Un code à saisir sur le site internet (offre_site) : `montant` porte alors un POURCENTAGE. ERPNext le crée et le suit,
# c'est le site qui le déduit. Il ne se pose jamais TOUT SEUL sur une commande saisie ici ; mais le client qui commande
# par téléphone peut le donner (son « oui » du 05/12/2026) : tapé dans « Bon de réduction », il retire son pourcentage
# de toutes les lignes, livraison comprise, SAUF l'installation (sa décision : « les 10 % ne touchent pas l'installation,
# partout » — le site fait de même), et la validation le supprime du site pour qu'il ne serve pas deux fois.
POURCENT_SITE = "Pourcentage sur le site"
PREFIXE_INSTALLATION = "M-I-"               # main d’œuvre d’installation (installation_commande.PREFIXE)
CHAMP_AVANT_CODE = "custom_prix_avant_code"    # ligne de commande : son prix avant le code du site
EMIS, UTILISE, EXPIRE, ANNULE = "Émis", "Utilisé", "Expiré", "Annulé"
MOTIF_EXCUSE = "Excuse pour un retard"
MOTIF_RELANCE = "Relance d’entretien"
MOTIF_FIDELITE = "Fidélité"                 # bon automatique des clients « Fiable » (bon_fidelite)
MOTIF_SITE = "Offre du site"                # code de réduction du site pour un client hors secteur (offre_site)
MOTIF_RETOUR = "Remise en service"          # client sans entretien depuis longtemps : le 3e SMS (relance_bon)
CHAMP_COMPLET = "entretien_complet"         # bon qui ne vaut que si tous les filtres dus sont changés (entretien_complet)
PREFIXE_MO = "M-E-"                      # main d’œuvre d’entretien (M-E-OD, M-E-PF, M-E-Ad…)
TOL = 0.0005

# Sans 0 / O / 1 / I : un code dicté au téléphone ou recopié d'un SMS ne se trompe pas.
ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"

DEFAUTS = {
    "montant_excuse": 10.0, "validite_excuse_jours": 365,
    # 10 DT (06/12/2026, grille uniforme : « un bon à domicile = 10 DT », 15 avant) ; 30 j : le planning est parfois plein
    "montant_appel": 10.0, "validite_appel_jours": 30,
    "montant_max": 30.0,
    "seuil_dette": 5.0, "jours_retard": 60,          # mauvais payeurs (fiabilite_paiement)
    "jours_retard_societes": 90,                     # sociétés (sur facture) et clients pros : délai toléré plus long
    "groupes_delai_long": "Compte Pro\nPro Grand Rayon\nQuincaillerie\nTechnicien",
    # badge Entretien des clients (badges_client)
    "badge_annulations": 2, "badge_relances_par_entretien": 3.0, "badge_relances_sans_entretien": 6,
    # 3e SMS de relance d'entretien (relance_bon) : éteint tant que la case n'est pas cochée
    "sms3_actif": 0, "sms3_part_bon": 50.0, "sms3_delai_jours": 14, "sms3_age_max_jours": 60, "sms3_max_par_jour": 20,
    # Bon de fidélité (bon_fidelite, ses décisions du 05/12/2026) : un client « Fiable » qui paie un entretien reçoit
    # 10 DT sur le suivant, valables 8 mois.
    "fidelite_actif": 1, "fidelite_montant": 10.0, "fidelite_validite_mois": 8,
    # Nouvelle règle du 06/12/2026 (ses mots : « un entretien à plein tarif, et un autre réservé à temps ») : le bon
    # naît après un entretien payé SANS bon, il vaut jusqu'à `fidelite_a_temps_mois` mois après cet entretien, un
    # rendez-vous pris avant cette date le garde jusqu'au jour du rendez-vous, et il est réservé au grand entretien
    # annuel (celui où T33, minéral ou alcalin sont dus). Chaque condition se coupe dans le réglage.
    "fidelite_a_temps_mois": 7, "fidelite_plein_tarif": 1, "fidelite_grand_entretien": 1, "fidelite_rdv_prolonge": 1,
    # « Entretien complet » (entretien_complet) : le bon ne se retire que si tous les filtres dus sont changés.
    "complet_fidelite": 1, "complet_retour": 1,
    # « Remise en service » (relance_bon, 06/12/2026) : le client sans entretien payé depuis `retour_mois` mois (ou
    # jamais) reçoit au 3e SMS la main d'œuvre offerte (ou `retour_montant` DT si le type est « Montant fixe »), une
    # seule fois. Un client seulement en retard reçoit le rappel sans bon : un bon ne récompense pas un retard.
    "retour_mois": 12, "retour_type": "Main d’œuvre offerte", "retour_montant": 15.0, "retour_une_fois": 1,
    # « Fait lui-même » (badges_client) : il achète ses cartouches sans payer de technicien depuis `seul_mois` mois.
    # Pas de bon à domicile ni de 3e SMS pour lui ; l'offre du site (10 %) s'il n'a rien racheté après les 2 SMS.
    "seul_actif": 1, "seul_mois": 12, "offre_site_fait_seul": 1,
    # Clients « Hors service » (hors_service, 06/12/2026 : « les vrais refus : envoie un bon de remise filtres ») : le
    # code du site à ceux qui ne veulent pas de technicien, un seul SMS « Remise en service » aux injoignables.
    "hors_actif": 1, "hors_filtres": 1, "hors_remise": 1, "hors_max_par_jour": 10, "hors_redite_mois": 12,
    # « La fidélisation, on l'applique sur tous nos secteurs d'activité » (06/12/2026 ; Grand Tunis seul le 05/12) :
    # bon de fidélité ET 3e SMS.
    "zone_gouvernorats": "Ariana\nBen Arous\nManouba\nTunis\nBizerte\nNabeul",
    # Offre du site (offre_site, ses décisions du 05/12/2026) : un client HORS SECTEUR dont les filtres sont dus et qui
    # n'a rien commandé après les 2 SMS reçoit un code de 10 % sur sa prochaine commande du site, valable 30 jours.
    "offre_site_actif": 1, "offre_site_pourcent": 10.0, "offre_site_validite_jours": 30, "offre_site_panier_max": 0.0,
    "offre_site_max_par_jour": 20,
    # « Rends le lancement à une date que je peux changer moi-même : j'attends un nouvel arrivage » (06/12/2026) :
    # l'offre du site a SA date, indépendante de celle des envois d'entretien (3e SMS, bon de fidélité).
    "offre_site_date_debut": "2027-01-02",
    # Campagne « jamais commandé » (offre_site, sa demande du 05/12/2026) : 5 % sur le site et sur une commande saisie
    # ici, hors installation, à tous les clients non pros qui n'ont jamais commandé. Lancée par un bouton.
    "campagne_pourcent": 5.0, "campagne_validite_jours": 30, "campagne_max_par_jour": 100, "campagne_redite_mois": 6,
    "campagne_lien": "www.aquaworldservicing.com", "campagne_lancee_le": "",
    "groupes_exclus": "Compte Pro\nPro Grand Rayon\nQuincaillerie\nTechnicien",
    # « Offrir un bon, laisse-le actif manuellement ; le truc automatique, on va le lancer à partir du 02/01/2027 »
    # (05/12/2026 nuit) : la date ne retient QUE les envois automatiques (3e SMS de relance, relance_bon). Le bon
    # offert à la main par une personne autorisée marche tout de suite. (Première version, le matin même : la date
    # bloquait tout, au 01/01/2027.)
    "date_debut": "2027-01-02",
    # SMS d'avis après entretien (avis_entretien, 06/12/2026 : « voici le lien, laisse-le paramétrable », « on commence
    # par les clients déjà fiables et on étend petit à petit », « le démarrage de l'avis, laisse-le paramétrable ») :
    # le lendemain d'un entretien payé, un SMS avec un lien — content → la fiche Google, pas content → les personnes
    # du tableau `avis_alertes` sont prévenues. Il a SA date de départ.
    "avis_actif": 1, "avis_date_debut": "2027-01-02", "avis_public": "Clients fiables seulement",
    "avis_lien_google": "https://g.page/r/CaM78NIhQtRPEBM/review",
    "avis_delai_jours": 1, "avis_redite_mois": 12, "avis_max_par_jour": 20,
    # Rythme des SMS (06/12/2026, son « oui ») : le code filtres part `suite_delai_jours` jours après un rappel resté
    # sans réponse (3e SMS ou SMS de réveil), une fois tous les `suite_redite_mois` mois (suite_filtres) ; le SMS de
    # réveil des « À requalifier » porte la remise en service (Maintenance/sms_reveil). Pourcentage, validité et jour
    # de départ du code : ceux de l'offre du site.
    "suite_actif": 1, "suite_delai_jours": 30, "suite_age_max_jours": 60, "suite_max_par_jour": 20, "suite_redite_mois": 12,
    "reveil_remise": 1,
}


# ── Fonctions pures ──────────────────────────────────────────────────────────

def nouveau_code(existe=lambda code: False, hasard=random) -> str:
    """« AW » + 5 caractères sans ambiguïté. `existe(code)` dit si le code est déjà pris."""
    for _essai in range(50):
        code = "AW" + "".join(hasard.choice(ALPHABET) for _i in range(5))
        if not existe(code):
            return code
    raise RuntimeError("Aucun code de bon libre")


def facteur_en_plus(item_tax_rate, taxes) -> float:
    """Ce que le client PAIE pour 1 du prix d'une ligne : 1 quand la TVA est déjà dans le prix (toutes nos commandes)
    ou absente (client exonéré) ; 1,19 quand elle s'ajoute au prix. Le bon vaut ce que le client paie en moins."""
    try:
        carte = json.loads(item_tax_rate) if isinstance(item_tax_rate, str) else (item_tax_rate or {})
    except ValueError:
        carte = {}
    total = 0.0
    for t in taxes or []:
        t = t if isinstance(t, dict) else t.as_dict()
        if t.get("included_in_print_rate") or t.get("charge_type") != "On Net Total":
            continue
        total += flt(carte.get(t.get("account_head"), t.get("rate")))
    return 1 + total / 100.0


def pas_commence(cfg: dict | None, jour) -> str | None:
    """Les envois AUTOMATIQUES n'ont pas encore commencé (`date_debut` du réglage) → la phrase à montrer ; None s'ils
    ont commencé. Ne concerne pas le bon offert à la main (« Offrir un bon »), ouvert dès maintenant. PURE."""
    debut = (cfg or {}).get("date_debut")
    if not debut or getdate(jour) >= getdate(debut):
        return None
    return "Les envois automatiques de bons commencent le %s." % formatdate(getdate(debut), "dd/MM/yyyy")


@frappe.whitelist(methods=["POST"])
def changer_la_date(date):
    """Le jour où les envois AUTOMATIQUES commencent (3e SMS, bon de fidélité, remise en service des clients « Hors
    service » et du SMS de réveil), changé depuis la page « Bilan des bons » (direction seule) — sa question du
    07/12/2026 : « sur les autres trucs, comment je peux paramétrer les dates de mise en service ? ». L'offre du site
    et le SMS d'avis ont chacun LEUR date (offre_site.changer_la_date, avis_entretien.regler)."""
    frappe.only_for("System Manager")
    jour = getdate(date)
    frappe.db.set_single_value(CONFIG, "date_debut", jour)
    frappe.clear_cache(doctype=CONFIG)
    return {"debut": str(jour), "attente": pas_commence({"date_debut": jour}, nowdate())}


def repartir(lignes: list[dict], type_reduction: str, montant: float) -> tuple[list[float], float]:
    """Les prix unitaires de la main d’œuvre une fois le bon retiré, et le montant RÉELLEMENT retiré de ce que le
    client paie.

    `lignes` : [{"prix_liste", "qty", "facteur"}] dans l'ordre de la commande (`facteur` : `facteur_en_plus`, 1 par
    défaut). « Main d’œuvre offerte » : tout à 0. Montant fixe : retiré ligne après ligne, jamais plus que la main
    d’œuvre (le reste du bon est perdu : il sert une fois)."""
    reste = None if type_reduction == MO_OFFERTE else max(flt(montant), 0.0)
    prix, retire = [], 0.0
    for l in lignes:
        qty, plr, f = flt(l.get("qty")), flt(l.get("prix_liste")), flt(l.get("facteur")) or 1.0
        total = plr * qty * f                                  # ce que le client paierait pour cette ligne
        if qty <= 0 or total <= 0:
            prix.append(plr)
            continue
        part = total if reste is None else min(reste, total)
        if reste is not None:
            reste -= part
        retire += part
        prix.append(round((total - part) / qty / f, 3))
    return prix, round(retire, 3)


def reduire_au_pourcentage(lignes: list[dict], pourcent: float) -> tuple[list[dict], float]:
    """Le code du site sur une commande saisie ici : chaque ligne perd `pourcent` % de son prix. PURE.

    `lignes` : [{"prix" (le prix actuel de la ligne), "avant" (son prix d'avant le code, 0 s'il n'a jamais été posé),
    "qty", "facteur", "hors_code" (ligne que le code ne touche jamais : l'installation)}]. Une ligne déjà réduite (son prix = son « avant » moins le pourcentage) n'est PAS réduite une
    2e fois : la commande se réenregistre sans que les prix glissent. Une ligne dont le prix a changé depuis (règle de
    prix rejouée, prix retapé) repart de son nouveau prix. → ([{"avant", "prix", "change"}], ce que le client paie en moins)."""
    p = min(max(flt(pourcent), 0.0), 100.0) / 100.0
    out, retire = [], 0.0
    for l in lignes:
        prix, avant, qty, f = flt(l.get("prix")), flt(l.get("avant")), flt(l.get("qty")), flt(l.get("facteur")) or 1.0
        if l.get("hors_code"):                       # réduite par une version d'avant la règle : elle reprend son prix
            out.append({"avant": 0.0, "prix": avant if avant > 0 else prix, "change": avant > 0})
            continue
        if qty <= 0 or prix <= 0:
            out.append({"avant": 0.0, "prix": prix, "change": bool(avant)})
            continue
        if avant > 0 and abs(prix - round(avant * (1 - p), 3)) <= TOL:
            out.append({"avant": avant, "prix": prix, "change": False})
        else:
            avant, nouveau = prix, round(prix * (1 - p), 3)
            out.append({"avant": avant, "prix": nouveau, "change": True})
            prix = nouveau
        retire += (avant - prix) * qty * f
    return out, round(retire, 3)


def raison_invalide(bon: dict, client: str | None, jour, commande: str | None = None) -> str | None:
    """Pourquoi ce bon ne peut pas servir sur cette commande — None s'il peut."""
    if not bon:
        return _("ce bon n'existe pas")
    if client and bon.get("client") != client:
        return _("il appartient à un autre client")
    if bon.get("statut") == UTILISE and commande and bon.get("commande") == commande:
        return None                                  # déjà utilisé… sur cette commande-ci
    if bon.get("statut") == UTILISE:
        return _("il a déjà été utilisé (commande {0})").format(bon.get("commande") or "?")
    if bon.get("statut") in (EXPIRE, ANNULE):
        return _("il est {0}").format(str(bon.get("statut")).lower())
    if bon.get("valable_jusquau") and getdate(bon["valable_jusquau"]) < getdate(jour):
        return _("il a expiré le {0}").format(formatdate(bon["valable_jusquau"], "dd/MM/yyyy"))
    return None


def texte_reduction(type_reduction: str, montant: float, sms: bool = False, complet: bool = False) -> str:
    """« 15 DT de réduction » / « la main d’œuvre offerte » ; version SMS sans caractère hors GSM-7.
    `complet` : le bon ne vaut que pour un entretien complet (tous les filtres dus changés) — dit en court dans un SMS."""
    if type_reduction == POURCENT_SITE:
        p = ("%.1f" % flt(montant)).rstrip("0").rstrip(".").replace(".", ",")
        return ("-%s%% sur notre site" if sms else _("%s %% sur une commande du site")) % p
    if sms:
        suite = " (entretien complet)" if complet else ""
    else:
        suite = _(" pour un entretien complet (tous les filtres dus changés)") if complet else ""
    if type_reduction == MO_OFFERTE:
        # SMS : « gratuite », pour ne pas écrire « vous offre la main-d'oeuvre offerte ».
        return ("la main-d'oeuvre gratuite" if sms else _("la main d’œuvre offerte")) + suite
    m = ("%.3f" % flt(montant)).rstrip("0").rstrip(".").replace(".", ",")
    return (("%s DT de reduction" if sms else _("%s DT de réduction")) % m) + suite


def champ_complet() -> bool:
    """Le champ « entretien complet » existe sur le bon (faux entre le déploiement du code et la migration)."""
    try:
        return bool(frappe.get_meta(DOCTYPE).has_field(CHAMP_COMPLET))
    except Exception:
        return False


def _champs_bon(*champs) -> list:
    """Les champs à lire sur un bon, avec « entretien complet » s'il existe."""
    return list(champs) + ([CHAMP_COMPLET] if champ_complet() else [])


def est_main_oeuvre_entretien(item_code: str | None) -> bool:
    return bool(item_code) and str(item_code).startswith(PREFIXE_MO)


# ── Réglage ──────────────────────────────────────────────────────────────────

def reglages() -> dict:
    """Le réglage en vigueur, défauts compris ; ne lève jamais (sans base : les défauts)."""
    out = dict(DEFAUTS, utilisateurs=[], avis_alertes=[])
    try:
        for champ, valeur in frappe.db.sql("select field, value from tabSingles where doctype = %s", (CONFIG,)):
            if champ in DEFAUTS and valeur not in (None, ""):
                out[champ] = valeur if isinstance(DEFAUTS[champ], str) else flt(valeur)
        # deux tableaux de personnes dans le même réglage : ceux qui offrent un bon, ceux qu'un client mécontent
        # prévient (avis_entretien). `parentfield` les sépare — sans lui, être prévenu donnerait le droit d'offrir.
        for ligne in frappe.get_all("Config Bons Reduction Utilisateur", filters={"parent": CONFIG},
                                    fields=["parentfield", "utilisateur"], order_by="idx asc"):
            if ligne.parentfield in ("utilisateurs", "avis_alertes"):
                out[ligne.parentfield].append(ligne.utilisateur)
    except Exception:
        pass
    out["groupes_exclus_liste"] = [g.strip() for g in str(out["groupes_exclus"]).split("\n") if g.strip()]
    out["groupes_delai_long_liste"] = [g.strip() for g in str(out["groupes_delai_long"]).split("\n") if g.strip()]
    return out


def poser_defauts() -> list:
    """Un champ AJOUTÉ au réglage n'a pas de valeur en base tant que le formulaire n'est pas enregistré, et le
    formulaire l'affiche alors à 0 : au premier « Enregistrer », 0 deviendrait la règle (0 client par jour…). On écrit
    donc les défauts manquants (after_migrate, idempotent). → les champs posés."""
    presents = {r[0] for r in frappe.db.sql("select field from tabSingles where doctype = %s", (CONFIG,))}
    champs = {f.fieldname for f in frappe.get_meta(CONFIG).fields}
    poses = []
    for champ, valeur in DEFAUTS.items():
        if champ in champs and champ not in presents and valeur != "":      # un défaut vide ne s'écrit pas (date vide)
            frappe.db.set_single_value(CONFIG, champ, valeur, update_modified=False)
            poses.append(champ)
    return poses


def peut_offrir(utilisateur: str | None = None, cfg: dict | None = None) -> bool:
    utilisateur = utilisateur or frappe.session.user
    if utilisateur == "Administrator" or "System Manager" in frappe.get_roles(utilisateur):
        return True
    return utilisateur in ((cfg or reglages()).get("utilisateurs") or [])


def _client_exclu(client: str, cfg: dict, pros: bool = False) -> str | None:
    """`pros` : la relance automatique des pros (relances_pro) offre, elle, un code à un client pro."""
    groupe = frappe.db.get_value("Customer", client, "customer_group")
    if not pros and groupe and groupe in cfg["groupes_exclus_liste"]:
        return _("Client du groupe « {0} » : il a déjà la ristourne, pas de bon de réduction.").format(groupe)
    # Client du partenaire (sa décision du 05/12/2026) : pas de bon — on prévient le partenaire (rattrapage).
    from customization_app import partenaire_clients as PC

    if PC.champs_presents() and cint(frappe.db.get_value("Customer", client, PC.CHAMP)):
        return _("Client du partenaire : pas de bon de réduction. Prévenez le partenaire.")
    return None


def paiement(client: str | None, cfg: dict | None = None) -> dict:
    """{niveau: ok | dette | surveiller, raison, dette} — le client paie-t-il bien ? (fiabilite_paiement)"""
    from customization_app import fiabilite_paiement as FP

    return FP.etat(client, cfg or reglages())


def refus_paiement(client: str, motif: str | None, cfg: dict | None = None, etat: dict | None = None) -> str | None:
    """Pourquoi on n'offre pas de bon à ce client à cause de ses paiements — None si on peut. Qui doit de l'argent
    n'a pas de bon (sauf d'excuse) ; un client « à surveiller » n'en reçoit que de la direction."""
    from customization_app import fiabilite_paiement as FP

    return FP.refus(etat or paiement(client, cfg), motif == MOTIF_EXCUSE, FP.est_direction())


def _bon_en_attente(client: str | None) -> str | None:
    """Le client a un bon, mais il doit de l'argent : le bon attend que la dette soit réglée. → la phrase à montrer."""
    etat = paiement(client)
    if etat["niveau"] != "dette":
        return None
    return etat["raison"] + " " + _("Son bon de réduction attend que la dette soit réglée.")


def _proposition(motif: str, cfg: dict) -> tuple[float, int]:
    """(montant proposé, jours de validité) pour ce motif."""
    if motif == MOTIF_EXCUSE:
        return flt(cfg["montant_excuse"]), cint(cfg["validite_excuse_jours"]) or 365
    return flt(cfg["montant_appel"]), cint(cfg["validite_appel_jours"]) or 30


# ── Le document ──────────────────────────────────────────────────────────────

def preparer_nouveau(doc):
    if not doc.code:
        doc.code = nouveau_code(lambda c: bool(frappe.db.exists(DOCTYPE, c)))
    doc.offert_par = doc.offert_par or frappe.session.user
    doc.statut = EMIS


def controler(doc):
    cfg = reglages()
    if doc.type_reduction == POURCENT_SITE:
        if not 0 < flt(doc.montant) <= 50:
            frappe.throw(_("Code du site : un pourcentage entre 1 et 50."), title=_("Bon de réduction"))
    elif doc.type_reduction == MONTANT_FIXE:
        if flt(doc.montant) <= 0:
            frappe.throw(_("Montant du bon : un nombre de dinars plus grand que 0."), title=_("Bon de réduction"))
        if flt(doc.montant) > flt(cfg["montant_max"]) + TOL:
            frappe.throw(_("Montant du bon : {0} DT au maximum (réglage des bons de réduction).").format(
                texte_reduction(MONTANT_FIXE, cfg["montant_max"]).split(" ")[0]), title=_("Bon de réduction"))
    else:
        doc.montant = 0
    if doc.is_new():
        exclu = _client_exclu(doc.client, cfg, pros=bool(doc.flags.get("pros_acceptes"))) or refus_paiement(doc.client, doc.motif, cfg)
        if exclu:
            frappe.throw(exclu, title=_("Bon de réduction"))


def bons_valides(client: str, jour=None, avec_site: bool = False) -> list[dict]:
    """Les bons « Émis » du client encore valables, le plus proche de sa fin d'abord. Sans `avec_site`, les codes du
    site n'y sont pas : eux ne se posent jamais sur une commande saisie ici."""
    if not client:
        return []
    filtres = {"client": client, "statut": EMIS, "valable_jusquau": [">=", jour or nowdate()]}
    if not avec_site:
        filtres["type_reduction"] = ["!=", POURCENT_SITE]
    return frappe.get_all(DOCTYPE, filters=filtres,
                          fields=_champs_bon("name", "code", "client", "statut", "motif", "type_reduction", "montant",
                                             "valable_jusquau", "commande"),
                          order_by="valable_jusquau asc, creation asc")


@frappe.whitelist()
def bons_des_clients(clients):
    """{client: {code, reduction, jusquau, motif}} — le bon EN COURS de chaque client d'une liste de cartes (liste
    d'appel, rattrapage) : la carte le montre à la place du bouton « Offrir un bon ». Ne lève jamais."""
    if isinstance(clients, str):
        clients = frappe.parse_json(clients or "[]")
    clients = [c for c in set(clients or []) if c][:500]
    if not clients or not frappe.has_permission("Customer", "read"):
        return {}
    out = {}
    try:
        for b in frappe.get_all(DOCTYPE, filters={"client": ["in", clients], "statut": EMIS, "valable_jusquau": [">=", nowdate()]},
                                fields=_champs_bon("name", "client", "motif", "type_reduction", "montant", "valable_jusquau"),
                                order_by="valable_jusquau desc, creation desc", limit_page_length=0):
            # le plus proche de sa fin en dernier : c'est lui qui reste (comme bons_valides, qui le sert en premier)
            out[b.client] = {"code": b.name, "motif": b.motif, "complet": bool(cint(b.get(CHAMP_COMPLET))),
                             "reduction": texte_reduction(b.type_reduction, b.montant, complet=bool(cint(b.get(CHAMP_COMPLET)))),
                             "site": b.type_reduction == POURCENT_SITE,
                             "jusquau": formatdate(b.valable_jusquau, "dd/MM/yyyy")}
    except Exception:
        return {}
    return out


def bon_a_venir(client: str | None) -> dict | None:
    """Le bon que la prochaine commande d'entretien de ce client recevra — pour le dire à qui la saisit (écran du
    technicien). None s'il n'en a pas de libre."""
    for b in bons_valides(client) if client else []:
        if not _pris_ailleurs(b.name, None):
            out = {"code": b.name, "reduction": texte_reduction(b.type_reduction, b.montant), "type": b.type_reduction,
                   "jusquau": formatdate(b.valable_jusquau, "dd/MM/yyyy")}
            if cint(b.get(CHAMP_COMPLET)):           # il ne vaut que si tous les filtres dus sont changés : on dit lesquels
                from customization_app import entretien_complet as EC

                etat = EC.etat_client(client)
                out.update(complet=True, connu=etat["connu"], dus=etat["dus"],
                           condition=(_("si vous changez {0}").format(EC.noms(etat["dus"])) if etat["dus"] else
                                      _("avec le changement des filtres") if not etat["connu"] else ""))
            attente = _bon_en_attente(client)
            if attente:
                out["attente"] = attente
            return out
    return None


def phrase_portail(bon: dict | None, magasin: bool = False) -> str:
    """Ce que le portail de rendez-vous dit du bon du client (06/12/2026 : jusque-là le client ne l'apprenait que par
    SMS). PURE. `bon` : ce que rend `bon_a_venir`. Un bon EN ATTENTE (le client doit de l'argent) n'est pas annoncé
    au client — il ne serait pas déduit — mais le magasin, qui réserve à sa place, le voit avec la raison."""
    if not bon or (bon.get("attente") and not magasin):
        return ""
    son = "son" if magasin else "votre"
    if bon.get("type") == MO_OFFERTE:
        quoi = "la main d’œuvre de " + son + " prochain entretien est offerte"
    else:
        quoi = str(bon.get("reduction") or "") + " sur la main d’œuvre de " + son + " prochain entretien"
    condition = " %s" % bon["condition"] if bon.get("condition") else ""
    if magasin:
        condition = condition.replace("si vous changez", "s’il change")
    phrase = "%s : %s%s, jusqu’au %s." % ("Ce client a un bon" if magasin else "Vous avez un bon", quoi, condition, bon.get("jusquau", ""))
    if magasin:
        return phrase + (" ⚠️ %s" % bon["attente"] if bon.get("attente") else " Il se déduit tout seul de la commande.")
    return phrase + " Il sera déduit tout seul le jour de l’entretien : rien à présenter."


def bon_du_portail(client: str | None, magasin: bool = False) -> dict | None:
    """{code, phrase} pour le portail de rendez-vous, ou None. Ne lève jamais : le portail s'ouvre toujours."""
    try:
        bon = bon_a_venir(client)
        phrase = phrase_portail(bon, magasin)
        return {"code": bon["code"], "phrase": phrase} if phrase else None
    except Exception:
        frappe.log_error(title="Bon de réduction — portail de rendez-vous", message=frappe.get_traceback())
        return None


def bons_pour_journee(clients: list, commandes: list) -> dict:
    """Pour « Ma journée », en deux lectures : {"clients": {client: bon que sa prochaine commande d'entretien recevra},
    "commandes": {commande: bon déjà déduit}}."""
    out = {"clients": {}, "commandes": {}}
    if not frappe.get_meta("Sales Order").has_field(CHAMP_BON):
        return out
    commandes = [c for c in set(commandes or []) if c]
    if commandes:
        for so in frappe.get_all("Sales Order", filters={"name": ["in", commandes], CHAMP_BON: ["is", "set"],
                                                         "docstatus": ["<", 2]}, fields=["name", CHAMP_BON, CHAMP_MONTANT]):
            out["commandes"][so.name] = {"code": so.get(CHAMP_BON), "montant": flt(so.get(CHAMP_MONTANT), 3)}
    clients = [c for c in set(clients or []) if c]
    if clients:
        bons = frappe.get_all(DOCTYPE, filters={"client": ["in", clients], "statut": EMIS, "valable_jusquau": [">=", nowdate()],
                                                "type_reduction": ["!=", POURCENT_SITE]},
                              fields=_champs_bon("name", "client", "type_reduction", "montant", "valable_jusquau"),
                              order_by="valable_jusquau asc, creation asc")
        pris = set(frappe.get_all("Sales Order", filters={CHAMP_BON: ["in", [b.name for b in bons]], "docstatus": ["<", 2]},
                                  pluck=CHAMP_BON)) if bons else set()
        for b in bons:
            if b.name not in pris:
                out["clients"].setdefault(b.client, {"code": b.name, "reduction": texte_reduction(b.type_reduction, b.montant),
                                                     "complet": bool(cint(b.get(CHAMP_COMPLET))),
                                                     "jusquau": formatdate(b.valable_jusquau, "dd/MM/yyyy")})
        for client, bon in out["clients"].items():       # peu de clients ont un bon : un contrôle par client
            attente = _bon_en_attente(client)
            if attente:
                bon["attente"] = attente
    return out


def pastille_carte(statut: str, main_oeuvre: str | None, client: str | None, commande: str | None, bons: dict) -> dict | None:
    """La pastille 🎁 d'une intervention de « Ma journée ». PURE. Commande déjà faite avec un bon : « déduit ». Sinon,
    intervention encore à faire, dont la main d’œuvre est de l'entretien, chez un client qui a un bon : annoncé."""
    fait = (bons.get("commandes") or {}).get(commande) if commande else None
    if fait:
        return {"code": fait["code"], "deduit": True, "montant": fait["montant"]}
    if commande or statut != "Open" or not est_main_oeuvre_entretien(main_oeuvre):
        return None
    b = (bons.get("clients") or {}).get(client)
    return dict(b, deduit=False) if b else None


# ── Sur la commande ──────────────────────────────────────────────────────────

def _champs_presents(doc) -> bool:
    return bool(doc.meta.has_field(CHAMP_BON))


def _lignes_mo(doc) -> list:
    return [l for l in (doc.get("items") or []) if est_main_oeuvre_entretien(l.item_code) and flt(l.qty) > 0]


def _pris_ailleurs(bon: str, commande: str | None) -> str | None:
    """Une AUTRE commande vivante (brouillon ou validée) porte déjà ce bon."""
    filtres = {CHAMP_BON: bon, "docstatus": ["<", 2]}
    if commande:
        filtres["name"] = ["!=", commande]
    return frappe.db.get_value("Sales Order", filtres, "name")


def _base_actuelle(ligne) -> float:
    """Une règle rejouée écrase le prix, mais laisse les deux anciens prix de la carte sur la ligne.
    La carte et le bon doivent reconnaître la même base pour que le bon soit rétabli avant la majoration."""
    return majoration_carte.prix_de_base(ligne.rate, ligne.get(majoration_carte.CHAMP_AVANT),
                                         ligne.get(majoration_carte.CHAMP_AVEC))


def _poser(ligne, prix: float):
    from customization_app.marge_minimale import _relever

    _relever(ligne, prix)


def appliquer_sur_commande(doc, method=None):
    """Après ERPNext et la marge minimale, avant la carte. À la validation, ERPNext a pu rejouer la règle
    de prix. On rétablit le bon du brouillon en repartant du prix de liste pour la main d’œuvre."""
    if doc.doctype != "Sales Order" or not majoration_carte._en_saisie(doc) or not _champs_presents(doc):
        return
    bon_nom = doc.get(CHAMP_BON) or None
    avant = doc.get_doc_before_save() if not doc.is_new() else None
    bon_avant = (avant or {}).get(CHAMP_BON) or None
    if doc.docstatus == 1:
        # Laisser passer un retrait ici validerait un prix réduit sans que marquer_utilise voie le bon.
        if bon_nom != bon_avant:
            frappe.throw(_("Enregistrez le changement de bon de réduction au brouillon avant de valider la commande."))
        if not bon_nom:
            return

    lignes = _lignes_mo(doc)

    # Bon retiré à la main d'un brouillon : la main d’œuvre revient à son prix de liste.
    if not bon_nom:
        if bon_avant and _code_site_pose(doc):
            _retirer_code_site(doc)                  # c'était un code du site : chaque ligne reprend son prix d'avant
            return
        if bon_avant:
            change = False
            for l in lignes:
                if flt(l.price_list_rate) > 0 and abs(_base_actuelle(l) - flt(l.price_list_rate)) > TOL:
                    _poser(l, flt(l.price_list_rate))
                    change = True
            doc.set(CHAMP_MONTANT, 0)
            _refaire_totaux(doc, change)
            return
        # NOUVELLE commande : le bon du client se pose tout seul.
        if not (doc.is_new() and lignes and doc.customer):
            return
        libres = [b for b in bons_valides(doc.customer, doc.transaction_date) if not _pris_ailleurs(b.name, None)]
        if not libres:
            return
        attente = _bon_en_attente(doc.customer)
        if attente:                                  # il doit de l'argent : le bon reste « Émis », pour plus tard
            if not doc.flags.get("bon_sans_message"):
                frappe.msgprint(_("Bon de réduction {0} non appliqué. {1}").format(libres[0].name, attente),
                                alert=True, indicator="orange")
            return
        # Un bon « entretien complet » ne se pose que si tous les filtres dus sont sur la commande ; sinon il attend
        # (la commande s'enregistre sans lui, et l'écran dit ce qui manque).
        choisi, incomplet = None, None
        for b in libres:
            manque = _manque_pour_complet(doc, b)
            if not manque:
                choisi = b
                break
            incomplet = incomplet or {"code": b.name, "reduction": texte_reduction(b.type_reduction, b.montant),
                                      "manque": manque["manque"], "phrase": manque["phrase"]}
        if not choisi:
            doc.flags.bon_incomplet = incomplet
            if not doc.flags.get("bon_sans_message"):
                frappe.msgprint(_("Bon de réduction {0} ({1}) en attente : il demande l’entretien complet. Il manque : "
                                  "{2}. Ajoutez-les, puis saisissez {0} dans « Bon de réduction ».").format(
                    incomplet["code"], incomplet["reduction"], incomplet["phrase"]), alert=True, indicator="orange")
            return
        bon_nom = choisi.name
        doc.set(CHAMP_BON, bon_nom)
    elif bon_nom != bon_avant:
        attente = _bon_en_attente(doc.customer)
        if attente:
            frappe.throw(_("Bon de réduction {0} : {1}").format(bon_nom, attente), title=_("Bon de réduction"))

    bon = frappe.db.get_value(DOCTYPE, bon_nom, _champs_bon("name", "code", "client", "statut", "type_reduction", "montant",
                                                            "valable_jusquau", "commande"), as_dict=True)
    raison = raison_invalide(bon, doc.customer, doc.transaction_date or nowdate(), doc.name)
    if not raison and _pris_ailleurs(bon_nom, None if doc.is_new() else doc.name):
        raison = _("il est déjà posé sur une autre commande")
    if raison:
        frappe.throw(_("Bon de réduction {0} : {1}.").format(bon_nom, raison), title=_("Bon de réduction"))
    if bon.type_reduction == POURCENT_SITE:
        _appliquer_code_site(doc, bon)
        return
    manque = _manque_pour_complet(doc, bon)
    if manque:                                       # bon tapé à la main, ou filtre retiré d'un brouillon qui le portait
        frappe.throw(_("Bon de réduction {0} : il demande l’entretien complet, et il manque sur cette commande : {1}. "
                       "Ajoutez-les, ou retirez le bon.").format(bon_nom, manque["phrase"]), title=_("Bon de réduction"))
    if not lignes:
        frappe.throw(_("Bon de réduction {0} : il porte sur la main d’œuvre d’entretien, et cette commande n'en a "
                       "pas. Retirez le bon, ou ajoutez la main d’œuvre.").format(bon_nom), title=_("Bon de réduction"))

    prix, retire = repartir([{"prix_liste": l.price_list_rate, "qty": l.qty,
                              "facteur": facteur_en_plus(l.get("item_tax_rate"), doc.get("taxes"))} for l in lignes],
                            bon.type_reduction, bon.montant)
    change = False
    for l, p in zip(lignes, prix):
        if abs(_base_actuelle(l) - p) > TOL:
            _poser(l, p)
            change = True
    _refaire_totaux(doc, change)
    if change or abs(flt(doc.get(CHAMP_MONTANT)) - retire) > TOL:
        doc.set(CHAMP_MONTANT, retire)
        if doc.flags.get("bon_sans_message"):        # l'écran du technicien l'affiche lui-même, à sa façon
            return
        frappe.msgprint(_("Bon de réduction {0} appliqué : {1} DT retirés de la main d’œuvre d’entretien.").format(
            bon_nom, ("%.3f" % retire).replace(".", ",")), alert=True, indicator="green")


def _manque_pour_complet(doc, bon) -> dict | None:
    """Ce bon demande l'entretien complet et la commande ne l'est pas → {manque, phrase} ; None s'il peut se poser."""
    if not bon or bon.get("type_reduction") == POURCENT_SITE or not cint(bon.get(CHAMP_COMPLET)):
        return None
    from customization_app import entretien_complet as EC

    c = EC.controle_commande(doc)
    return {"manque": c["manque"], "phrase": c["phrase"]} if c["manque"] else None


def _code_site_pose(doc) -> bool:
    return any(flt(l.get(CHAMP_AVANT_CODE)) > 0 for l in (doc.get("items") or []))


def _retirer_code_site(doc):
    change = False
    for l in doc.get("items") or []:
        avant = flt(l.get(CHAMP_AVANT_CODE))
        if avant > 0:
            if abs(_base_actuelle(l) - avant) > TOL:
                _poser(l, avant)
                change = True
            l.set(CHAMP_AVANT_CODE, 0)
    doc.set(CHAMP_MONTANT, 0)
    _refaire_totaux(doc, change)


def _appliquer_code_site(doc, bon):
    """Le code du site donné au téléphone : son pourcentage sur les lignes de la commande saisie ici, livraison
    comprise, installation exceptée."""
    if doc.get("woocommerce_id"):
        frappe.throw(_("Bon de réduction {0} : cette commande vient du site, le code y a déjà été déduit.").format(bon.name),
                     title=_("Bon de réduction"))
    if not frappe.get_meta("Sales Order Item").has_field(CHAMP_AVANT_CODE):
        frappe.throw(_("Bon de réduction {0} : le champ « prix avant le code » manque sur les lignes de commande "
                       "(migration à passer).").format(bon.name), title=_("Bon de réduction"))
    lignes = list(doc.get("items") or [])
    resultat, retire = reduire_au_pourcentage(
        [{"prix": _base_actuelle(l), "avant": l.get(CHAMP_AVANT_CODE), "qty": l.qty,
          "facteur": facteur_en_plus(l.get("item_tax_rate"), doc.get("taxes")),
          "hors_code": str(l.item_code or "").startswith(PREFIXE_INSTALLATION)} for l in lignes], bon.montant)
    change = False
    for l, r in zip(lignes, resultat):
        l.set(CHAMP_AVANT_CODE, r["avant"])
        if r["change"] and abs(_base_actuelle(l) - r["prix"]) > TOL:
            _poser(l, r["prix"])
            change = True
    _refaire_totaux(doc, change)
    if change or abs(flt(doc.get(CHAMP_MONTANT)) - retire) > TOL:
        doc.set(CHAMP_MONTANT, retire)
        if not doc.flags.get("bon_sans_message"):
            frappe.msgprint(_("Code du site {0} appliqué : {1} retirés de toutes les lignes sauf l'installation, soit {2} DT.").format(
                bon.name, texte_reduction(POURCENT_SITE, bon.montant).split(" sur ")[0], ("%.3f" % retire).replace(".", ",")),
                alert=True, indicator="green")


def _refaire_totaux(doc, change: bool):
    """À la validation, retrouver les parts du brouillon avant d’imputer l’arrondi à la dernière échéance."""
    if not change:
        return
    doc.calculate_taxes_and_totals()
    if doc.docstatus == 1 and len(doc.get("payment_schedule") or []) > 1:
        # ERPNext a réparti le prix de la règle entre les échéances. Enlever toute la différence
        # à la dernière seule pourrait la rendre négative.
        doc.set_payment_schedule()
    majoration_carte._realigner_echeancier(doc, majoration_carte._total(doc), par_carte=[])


def marquer_utilise(doc, method=None):
    """on_submit de la commande."""
    bon = _champs_presents(doc) and doc.get(CHAMP_BON)
    if not bon:
        return
    if frappe.db.get_value(DOCTYPE, bon, "type_reduction") == POURCENT_SITE:
        from customization_app import offre_site

        offre_site.retirer_du_site(bon)              # lève si le code a déjà servi sur le site
    frappe.db.set_value(DOCTYPE, bon, {"statut": UTILISE, "commande": doc.name,
                                       "utilise_le": doc.transaction_date or nowdate(),
                                       "montant_applique": flt(doc.get(CHAMP_MONTANT))})
    _trace_client(doc.customer, _("🎁 Bon de réduction {0} utilisé sur la commande {1} : − {2} DT.").format(
        bon, doc.name, ("%.3f" % flt(doc.get(CHAMP_MONTANT))).replace(".", ",")))


def liberer(doc, method=None):
    """on_cancel de la commande : le bon peut resservir (s'il n'a pas expiré entre-temps)."""
    bon = _champs_presents(doc) and doc.get(CHAMP_BON)
    if not bon or frappe.db.get_value(DOCTYPE, bon, "commande") != doc.name:
        return
    fin = frappe.db.get_value(DOCTYPE, bon, "valable_jusquau")
    encore = getdate(fin) >= getdate(nowdate())
    frappe.db.set_value(DOCTYPE, bon, {"statut": EMIS if encore else EXPIRE,
                                       "commande": None, "utilise_le": None, "montant_applique": 0})
    if encore and frappe.db.get_value(DOCTYPE, bon, "type_reduction") == POURCENT_SITE:
        from customization_app import offre_site

        offre_site.remettre_sur_le_site(bon)         # le code peut resservir : il revient aussi sur le site
    _trace_client(doc.customer, (_("🎁 Bon de réduction {0} de nouveau disponible : la commande {1} est annulée.") if encore
                                 else _("🎁 Bon de réduction {0} : la commande {1} est annulée, mais le bon a expiré.")).format(
        bon, doc.name))


def _trace_client(client: str | None, texte: str):
    """Une ligne dans le fil de la fiche client. Ne bloque jamais la commande."""
    if not client:
        return
    try:
        frappe.get_doc({"doctype": "Comment", "comment_type": "Info", "reference_doctype": "Customer",
                        "reference_name": client, "content": texte}).insert(ignore_permissions=True)
    except Exception:
        frappe.log_error(title="Bon de réduction — trace sur la fiche client", message=frappe.get_traceback())


def historique(client: str) -> list[dict]:
    """TOUS les bons du client, le plus récent d'abord — pour l'historique client (📜) : un bon utilisé, expiré ou
    annulé n'est jamais effacé."""
    bons = frappe.get_all(DOCTYPE, filters={"client": client},
                          fields=_champs_bon("name", "statut", "motif", "type_reduction", "montant", "valable_jusquau", "creation",
                                             "offert_par", "commande", "utilise_le", "montant_applique", "note"),
                          order_by="creation desc", limit_page_length=50)
    noms = {u.name: u.full_name for u in frappe.get_all("User", filters={"name": ["in", list({b.offert_par for b in bons if b.offert_par})]},
                                                         fields=["name", "full_name"])} if bons else {}
    return [{"code": b.name, "statut": b.statut, "motif": b.motif,
             "reduction": texte_reduction(b.type_reduction, b.montant, complet=bool(cint(b.get(CHAMP_COMPLET)))),
             "offert_le": str(b.creation)[:10], "offert_par": noms.get(b.offert_par) or b.offert_par or "",
             "jusquau": str(b.valable_jusquau or ""), "commande": b.commande or "",
             "utilise_le": str(b.utilise_le or ""), "retire": flt(b.montant_applique, 3), "note": b.note or ""} for b in bons]


def expirer_les_bons():
    """Chaque nuit : un bon « Émis » dont la date est passée devient « Expiré »."""
    for nom in frappe.get_all(DOCTYPE, filters={"statut": EMIS, "valable_jusquau": ["<", nowdate()]}, pluck="name"):
        frappe.db.set_value(DOCTYPE, nom, "statut", EXPIRE)


# ── Offrir un bon ────────────────────────────────────────────────────────────

def _numero(client: str) -> str | None:
    from customization_app.customize_erpnext.doctype.compagne_sms.compagne_sms import traiter_numero_tel

    c = frappe.db.get_value("Customer", client, ["custom_liste_telephone", "mobile_no"], as_dict=True) or {}
    numeros = traiter_numero_tel(c.get("custom_liste_telephone") or "") or traiter_numero_tel(c.get("mobile_no") or "")
    return numeros[0] if numeros else None


def _email(client: str) -> str | None:
    from customization_app import bons_email

    return bons_email.adresse(client)


def message_sms(motif: str, nom_client: str, type_reduction: str, montant: float, fin, code: str, modeles=None,
                complet: bool = False) -> str:
    from customization_app import modeles_sms as M

    T = modeles or M.textes()
    try:
        lien = frappe.utils.get_url("/rdv")
    except Exception:
        lien = ""
    modele = "bon_excuse" if motif == MOTIF_EXCUSE else "bon_fidelite" if motif == MOTIF_FIDELITE else "bon_offert"
    return M.rendre(T[modele], {
        "nom_client": " ".join(str(nom_client or "").split()),
        "reduction": texte_reduction(type_reduction, montant, sms=True, complet=complet),
        "date": formatdate(fin, "dd/MM/yyyy"), "code": code, "lien_rdv": lien, "signature": T["signature"]})


@frappe.whitelist()
def preparer(client, motif=None):
    """Ce que la fenêtre « Offrir un bon » doit savoir : droit, montant proposé, validité, bon déjà en cours, SMS."""
    cfg = reglages()
    motif = motif or MOTIF_RELANCE
    montant, jours = _proposition(motif, cfg)
    fin = add_days(nowdate(), jours)
    nom = frappe.db.get_value("Customer", client, "customer_name") or client
    from customization_app import fiabilite_paiement as FP

    etat = paiement(client, cfg)
    return {
        "autorise": peut_offrir(cfg=cfg),
        "exclu": _client_exclu(client, cfg),
        # mauvais payeur : `refus` = pas de bon pour ce motif ; `avertissement` = on peut, mais voici ce qu'il faut savoir
        "paiement": etat, "refus": refus_paiement(client, motif, cfg, etat),
        "avertissement": FP.avertissement(etat, motif == MOTIF_EXCUSE),
        "en_cours": bons_valides(client, avec_site=True), "montant": montant, "montant_max": flt(cfg["montant_max"]),
        "valable_jusquau": fin, "telephone": _numero(client), "email": _email(client), "nom_client": nom,
        "sms": message_sms(motif, nom, MONTANT_FIXE, montant, fin, "AWXXXXX"),
        "motifs": [MOTIF_EXCUSE, MOTIF_RELANCE, "Geste commercial"],
    }


@frappe.whitelist()
def apercu_sms(client, motif, montant=None, main_oeuvre_offerte=0, valable_jusquau=None):
    """Le SMS tel qu'il partira (code d'exemple), avec son nombre de segments."""
    from customization_app import modeles_sms as M

    nom = frappe.db.get_value("Customer", client, "customer_name") or client
    texte = message_sms(motif, nom, MO_OFFERTE if cint(main_oeuvre_offerte) else MONTANT_FIXE, flt(montant),
                        valable_jusquau or nowdate(), "AWXXXXX")
    a = M.analyser(texte)
    return {"texte": a["texte"], "segments": a["segments"], "unicode": a["unicode"]}


@frappe.whitelist(methods=["POST"])
def offrir(client, motif, montant=None, main_oeuvre_offerte=0, valable_jusquau=None, tache=None, liste_appel=None,
           sms=1, note=None, entretien_complet=0):
    """Crée le bon et prévient le client par SMS, et par e-mail en plus si sa fiche a une adresse (bons_email).
    `sms` = « prévenir le client » : 0 = ni SMS ni e-mail. Un seul bon en cours par client : s'il en a déjà un, on le rend."""
    cfg = reglages()
    if not peut_offrir(cfg=cfg):
        frappe.throw(_("Vous n'êtes pas dans la liste des personnes qui peuvent offrir un bon de réduction."),
                     frappe.PermissionError)
    en_cours = bons_valides(client, avec_site=True)
    if en_cours:
        frappe.throw(_("Ce client a déjà un bon en cours : {0}, valable jusqu'au {1}.").format(
            en_cours[0].name, formatdate(en_cours[0].valable_jusquau, "dd/MM/yyyy")), title=_("Bon de réduction"))
    propose, jours = _proposition(motif, cfg)
    doc = frappe.new_doc(DOCTYPE)
    doc.update({"client": client, "motif": motif,
                "type_reduction": MO_OFFERTE if cint(main_oeuvre_offerte) else MONTANT_FIXE,
                "montant": flt(montant) if montant not in (None, "") else propose,
                "valable_jusquau": valable_jusquau or add_days(nowdate(), jours),
                "tache": tache or None, "liste_appel": liste_appel or None, "note": note or None})
    if champ_complet():
        doc.set(CHAMP_COMPLET, 1 if cint(entretien_complet) else 0)
    doc.insert(ignore_permissions=True)

    from customization_app import bons_email

    envoi = envoyer_sms(doc) if cint(sms) else {"etat": "non demandé"}
    courriel = bons_email.envoyer_bon(doc) if cint(sms) else {"etat": "non demandé"}
    frappe.get_doc({"doctype": "Comment", "comment_type": "Info", "reference_doctype": "Customer",
                    "reference_name": client,
                    "content": _("🎁 Bon de réduction {0} offert ({1}) : {2}, valable jusqu'au {3}. SMS : {4}. E-mail : {5}.").format(
                        doc.name, motif, texte_reduction(doc.type_reduction, doc.montant, complet=bool(cint(doc.get(CHAMP_COMPLET)))),
                        formatdate(doc.valable_jusquau, "dd/MM/yyyy"), envoi["etat"], courriel["etat"])}).insert(ignore_permissions=True)
    return {"bon": doc.name, "reduction": texte_reduction(doc.type_reduction, doc.montant, complet=bool(cint(doc.get(CHAMP_COMPLET)))),
            "valable_jusquau": doc.valable_jusquau, "sms": envoi, "email": courriel}


def envoyer_sms(doc) -> dict:
    """Le SMS du bon. Sur le dev : simulé (les vrais numéros sont dans la base). Ne lève jamais : le bon existe déjà."""
    from customization_app.customize_erpnext.doctype.compagne_sms.compagne_sms import envoyer_sms_verifie, simulation_dev

    numero = _numero(doc.client)
    texte = message_sms(doc.motif, doc.nom_client or doc.client, doc.type_reduction, doc.montant,
                        doc.valable_jusquau, doc.name, complet=bool(cint(doc.get(CHAMP_COMPLET))))
    if not numero:
        etat = "pas de numéro de mobile sur la fiche"
    elif simulation_dev():
        etat = "simulé (dev) vers %s" % numero
    else:
        try:
            envoyer_sms_verifie(numero, texte, tentatives=2)
            etat = "envoyé au %s" % numero
        except Exception:
            frappe.log_error(title="Bon de réduction — SMS non parti", message=frappe.get_traceback())
            etat = "échec de l'envoi au %s" % numero
    valeurs = {"sms_texte": texte}
    if etat.startswith(("envoyé", "simulé")):
        valeurs["sms_envoye_le"] = now_datetime()
    frappe.db.set_value(DOCTYPE, doc.name, valeurs)
    return {"etat": etat, "texte": texte, "numero": numero}


@frappe.whitelist()
def annuler(bon):
    """Retire un bon « Émis » (offert par erreur)."""
    if not peut_offrir():
        frappe.throw(_("Non autorisé."), frappe.PermissionError)
    if frappe.db.get_value(DOCTYPE, bon, "statut") != EMIS:
        frappe.throw(_("Seul un bon « Émis » peut être annulé."), title=_("Bon de réduction"))
    if _pris_ailleurs(bon, None):
        frappe.throw(_("Ce bon est posé sur la commande {0} : retirez-le d'abord de la commande.").format(
            _pris_ailleurs(bon, None)), title=_("Bon de réduction"))
    frappe.db.set_value(DOCTYPE, bon, "statut", ANNULE)
    return {"bon": bon, "statut": ANNULE}
