"""Politique de paiement des clients, par groupe de clients (07/12/2026).

Demande : « comment je définis une politique de paiement des clients, et par groupe de clients, pour pouvoir mesurer
ça après dans les primes ». Ses règles : compte pro, deux mois de dette au plus par commande ; quincaillerie, quinze
jours, après il faut un chèque ou une traite ; l'entrée en banque du chèque / de la traite au plus tard trois mois
après la vente.

LE RÉGLAGE : « Config Prime », onglet « Suivi des paiements », tableau « Politique de paiement » — une ligne par
groupe de clients (une ligne SANS groupe vaut pour tous les autres), avec deux délais comptés depuis la LIVRAISON :
- `jours_dette` : la dette acceptée sans papier. Passé ce délai la vente doit être payée, ou couverte par un chèque /
  une traite reçu ;
- `jours_echeance` : le chèque / la traite doit être entré en banque dans ce délai (0 = pas de règle).
Un groupe sans ligne (et sans ligne « tous les autres ») n'a pas de règle : ses ventes ne sont pas jugées.
CLIENT FACTURÉ AU MOIS (fiche client, « Generation facture mensuelle = Oui ») : les deux délais partent de la DATE DE SA
FACTURE (le dernier jour du mois de la livraison tant qu'elle n'est pas faite), pas de chaque livraison.

LES FAITS, commande par commande :
- ce qu'elle doit encore aujourd'hui : `rapport_prime._dettes_ouvertes` (la règle de « Relance paiements ») ;
- quand elle a été réglée : l'échéancier de la commande, que la caisse réécrit à chaque règlement (la ligne « Dette non
  payée » devient Espèces / Chèque / Virement, datée du jour du règlement), ET les pièces de paiement qui la visent
  (un client pro paie la facture du mois : l'échéancier de la commande n'est alors pas réécrit) ;
- quand son chèque / sa traite est entré en banque : la pièce de paiement posée sur un compte de banque (le
  portefeuille « Chèques » / « Traite Bancaire » n'est pas la banque). Un chèque encore en portefeuille n'est pas jugé
  sur son échéance : elle n'est saisie nulle part.
LIMITE CONNUE : le jour où le client REMET un chèque / une traite n'est pas saisi de façon sûre (la ligne de
l'échéancier porte tantôt ce jour, tantôt l'échéance). Un chèque / une traite est donc jugé sur le seul délai de
banque, pas sur « remis dans les 15 jours ». Et une vente dont on ne retrouve aucun règlement n'est PAS jugée.

LE VERDICT (`juger`, PURE) :
- « ok »     : payée dans la règle ;
- « delai »  : encore en dette, mais dans le délai ;
- « hors »   : encore en dette après le délai, ou chèque / traite revenu impayé — à relancer en premier ;
- « retard » : soldée aujourd'hui, mais payée après le délai (ou chèque / traite entré en banque trop tard).
Un reste de moins de `SEUIL` dinars (timbre, arrondi) ne met pas une vente hors règle.

Rien ici ne touche à la prime : on MONTRE et on MESURE (décision du 07/12/2026 : « afficher seulement »).
"""
from __future__ import annotations

from collections import defaultdict

import frappe
from frappe.utils import add_days, cint, date_diff, flt, get_last_day, getdate, nowdate

OK, DELAI, HORS, RETARD = "ok", "delai", "hors", "retard"
SEUIL = 5.0                                   # en dessous, c'est un arrondi, pas une dette (comme fiabilite_paiement)
# Ses règles du 07/12/2026, posées une fois : (groupe, dette acceptée en jours, entrée en banque en jours).
# « Technicien : dette sans papier 15 jours maximum, 30 jours en banque ; grand rayon : 15 jours et un mois en banque. »
REGLES_DEFAUT = (("Compte Pro", 60, 90), ("Quincaillerie", 15, 90), ("Technicien", 15, 30), ("Pro Grand Rayon", 15, 30))
# Lignes d'échéancier qui ne sont pas un règlement du client à juger.
MODES_HORS = ("Dette non payée", "Retenue a la source vente", "Avoir client", "Perte de paiement")
PORTEFEUILLES = ("Chèques - A&S", "Traite Bancaire - A&S")       # chèque / traite reçu, pas encore en banque
COMPTES_DETTE = ("Dettes - A&S", "Chèques sans provision - A&S", "Traite Bancaire sans provision - A&S", "Livraison Aramex - A&S")
AVANCE_JOURS = 365                            # un acompte peut précéder la livraison


# ------------------------------------------------------------------ règles pures


def regle_du_groupe(regles: dict | None, groupe: str | None) -> dict | None:
    """La règle d'un groupe de clients : sa ligne, sinon la ligne « tous les autres », sinon rien. PURE."""
    regles = regles or {}
    return (regles.get("groupes") or {}).get(groupe) or regles.get("defaut")


def depart_du_delai(livree_le, mensuel: bool = False, facture_le=None):
    """Le jour d'où partent les délais. PURE. Client ordinaire : la livraison. Client FACTURÉ AU MOIS (« en fait j'ai
    des clients qui sont facturés mensuellement, leur règle de dette doit prendre en compte ça », 07/12/2026) : la
    date de la facture qui couvre la commande ; pas encore facturée, le dernier jour du mois de la livraison — le
    jour où la facture du mois sera faite. Jamais avant la livraison."""
    if not livree_le:
        return None
    livree_le = getdate(livree_le)
    if not mensuel:
        return livree_le
    return max(getdate(facture_le), livree_le) if facture_le else get_last_day(livree_le)


def est_papier(mode: str | None) -> bool:
    """Un chèque ou une traite. PURE."""
    m = (mode or "").strip().lower()
    return m.startswith("chèque") or m.startswith("cheque") or m.startswith("traite")


def juger(regle: dict | None, livree_le, reglements=(), entrees_banque=(), dette: dict | None = None,
          aujourdhui=None, seuil: float = SEUIL) -> dict | None:
    """Le verdict d'une vente livrée. PURE.

    regle : {"jours_dette", "jours_echeance"} ; livree_le : jour d'où partent les délais (`depart_du_delai`) ; reglements : [(jour, montant)] des
    règlements en espèces / virement / carte ; entrees_banque : [(jour, montant)] des chèques / traites (jour d'entrée
    en banque, ou le jour noté sur la commande) ; dette : ce qui reste dû aujourd'hui ({"montant", "natures"}).
    → {"etat", "retard" (jours), "motif", "limite", "limite_banque", "reste" (jours avant la limite, si « delai »)}.
    None sans règle, sans date de livraison, ou SANS AUCUN FAIT (ni dette ni règlement retrouvé) : on ne dit pas
    « payée dans la règle » d'une vente dont on ne retrouve pas le paiement."""
    if not regle or not livree_le:
        return None
    jour = getdate(aujourdhui or nowdate())
    limite = add_days(getdate(livree_le), cint(regle.get("jours_dette")))
    # Sans règle propre aux chèques / traites, ils suivent le délai de la dette.
    limite_banque = add_days(getdate(livree_le), cint(regle["jours_echeance"])) if cint(regle.get("jours_echeance")) else limite
    out = {"etat": OK, "retard": 0, "motif": None, "limite": str(limite), "limite_banque": str(limite_banque)}
    if dette and flt(dette.get("montant")) >= flt(seuil):
        impaye = any("sans provision" in (n or "").lower() for n in dette.get("natures") or [])
        retard = date_diff(jour, limite)
        if impaye:
            return dict(out, etat=HORS, motif="impaye", retard=max(retard, 0))
        if retard > 0:
            return dict(out, etat=HORS, motif="dette", retard=retard)
        return dict(out, etat=DELAI, motif="dette", reste=-retard)
    payes = [(j, m) for j, m in reglements or [] if j and flt(m) >= flt(seuil)]
    papiers = [(j, m) for j, m in entrees_banque or [] if j and flt(m) >= flt(seuil)]
    if not payes and not papiers:
        return None
    tard = max([date_diff(getdate(j), limite) for j, _m in payes] or [0])
    tard_banque = max([date_diff(getdate(j), limite_banque) for j, _m in papiers] or [0])
    if tard > 0 and tard >= tard_banque:
        return dict(out, etat=RETARD, motif="paye_tard", retard=tard)
    if tard_banque > 0:
        return dict(out, etat=RETARD, motif="banque_tard", retard=tard_banque)
    return out


def resume(situations) -> dict:
    """Le compte des ventes jugées. « Dans la règle » = payées à temps + encore dans le délai. PURE."""
    r = {OK: 0, DELAI: 0, HORS: 0, RETARD: 0}
    for s in situations or []:
        if s and s.get("etat") in r:
            r[s["etat"]] += 1
    total = sum(r.values())
    dans = r[OK] + r[DELAI]
    return {"total": total, "dans_la_regle": dans, "hors": r[HORS], "retard": r[RETARD], "delai": r[DELAI],
            "taux": round(100.0 * dans / total, 1) if total else None}


def clients_hors_regle(ventes) -> dict[str, dict]:
    """Par client, ses ventes HORS RÈGLE aujourd'hui : {client: {"ventes", "retard" (le pire), "montant"}}. PURE.
    ventes : [{"client", "situation", "montant"}]."""
    out = {}
    for v in ventes or []:
        s = v.get("situation") or {}
        if s.get("etat") != HORS:
            continue
        e = out.setdefault(v["client"], {"ventes": 0, "retard": 0, "montant": 0.0, "impaye": False})
        e["ventes"] += 1
        e["retard"] = max(e["retard"], cint(s.get("retard")))
        e["montant"] = flt(e["montant"] + flt(v.get("montant")), 3)
        e["impaye"] = e["impaye"] or s.get("motif") == "impaye"
    return out


# ------------------------------------------------------------------ lecture


def regles() -> dict:
    """{"groupes": {groupe: règle}, "defaut": règle ou None} lu dans « Config Prime ». Vide = aucune règle."""
    out = {"groupes": {}, "defaut": None}
    if not frappe.db.exists("DocType", "Config Prime") or not frappe.get_meta("Config Prime").has_field("politique_paiement"):
        return out
    for l in frappe.get_cached_doc("Config Prime").get("politique_paiement") or []:
        regle = {"groupe": l.customer_group or None, "jours_dette": cint(l.jours_dette), "jours_echeance": cint(l.jours_echeance)}
        if l.customer_group:
            out["groupes"][l.customer_group] = regle
        else:
            out["defaut"] = regle
    return out


def a_des_regles(r: dict | None = None) -> bool:
    r = regles() if r is None else r
    return bool(r.get("groupes") or r.get("defaut"))


def _echeancier(commandes: tuple) -> tuple[dict, dict]:
    """({commande: [(jour, montant)] réglés en espèces / virement / carte}, {commande: idem en chèque / traite}) :
    les lignes de l'échéancier de la commande (hors dette, retenue, avoir, perte). Le jour d'une ligne chèque / traite
    est tantôt celui de sa remise, tantôt celui de son échéance : elle est jugée sur le délai de banque."""
    payes, papiers = defaultdict(list), defaultdict(list)
    if commandes:
        for r in frappe.db.sql("""
            SELECT parent, mode_of_payment, due_date, payment_amount FROM `tabPayment Schedule`
            WHERE parenttype = 'Sales Order' AND parent IN %s AND IFNULL(mode_of_payment, '') NOT IN %s""",
                               (commandes, MODES_HORS), as_dict=True):
            (papiers if est_papier(r.mode_of_payment) else payes)[r.parent].append((r.due_date, flt(r.payment_amount)))
    return payes, papiers


def _pieces(commandes: tuple, clients: tuple, depuis) -> tuple[dict, dict]:
    """Les pièces de paiement de ces commandes, mêmes deux listes que `_echeancier`. Espèces / virement / carte : le
    jour de la pièce. Chèque / traite : le jour où il est ENTRÉ EN BANQUE (pièce posée sur un compte de banque ; la
    date du chèque si elle est plus tardive) — encore en portefeuille, il n'est pas jugé. La pièce vise la commande, ou
    la facture du mois : elle revient alors à sa commande d'origine, sans rien deviner (`commande_d_une_dette`)."""
    from customization_app.rapport_prime import COMPTE_PERTE, commande_d_une_dette

    payes, papiers = defaultdict(list), defaultdict(list)
    if not commandes or not clients:
        return payes, papiers
    exclus = tuple(set(PORTEFEUILLES) | set(COMPTES_DETTE)
                   | set(frappe.get_all("Account", filters={"account_name": COMPTE_PERTE}, pluck="name"))) or ("",)
    source = "pe.custom_source_sales_order" if frappe.db.has_column("Payment Entry", "custom_source_sales_order") else "NULL"
    rows = frappe.db.sql(f"""
        SELECT pe.name AS piece, pe.mode_of_payment AS mode, pe.posting_date AS jour, pe.reference_date AS jour_piece,
               {source} AS source, pe.remarks AS remarque,
               r.reference_doctype AS dt, r.reference_name AS dn, r.allocated_amount AS montant
        FROM `tabPayment Entry` pe
        JOIN `tabPayment Entry Reference` r ON r.parent = pe.name
        WHERE pe.docstatus = 1 AND pe.payment_type = 'Receive' AND pe.party_type = 'Customer'
          AND pe.party IN %(clients)s AND pe.posting_date >= %(depuis)s
          AND IFNULL(pe.mode_of_payment, '') NOT IN %(modes)s AND pe.paid_to NOT IN %(exclus)s
          AND r.reference_doctype IN ('Sales Order', 'Sales Invoice')
    """, {"clients": clients, "depuis": depuis, "modes": MODES_HORS, "exclus": exclus}, as_dict=True)
    factures = tuple({r.dn for r in rows if r.dt == "Sales Invoice"})
    commandes_facture = defaultdict(list)
    if factures:
        for f in frappe.db.sql("""
            SELECT DISTINCT parent, sales_order FROM `tabSales Invoice Item`
            WHERE parent IN %s AND IFNULL(sales_order, '') != ''""", (factures,), as_dict=True):
            commandes_facture[f.parent].append(f.sales_order)
    voulues = set(commandes)
    for r in rows:
        commande = r.dn if r.dt == "Sales Order" else commande_d_une_dette(r.source, r.remarque, commandes_facture.get(r.dn))
        if commande not in voulues:
            continue
        if est_papier(r.mode):
            papiers[commande].append((max(getdate(r.jour), getdate(r.jour_piece or r.jour)), flt(r.montant)))
        else:
            payes[commande].append((r.jour, flt(r.montant)))
    return payes, papiers


def _clients(clients: tuple) -> dict[str, dict]:
    """{client: {"groupe", "mensuel"}} — « mensuel » : la fiche client porte « Generation facture mensuelle = Oui »."""
    if not clients:
        return {}
    mensuel = ("custom_generation_facture_mensuelle" if frappe.db.has_column("Customer", "custom_generation_facture_mensuelle")
               else "NULL")
    return {r.name: {"groupe": r.customer_group, "mensuel": (r.mensuel or "") == "Oui"} for r in frappe.db.sql(
        f"SELECT name, customer_group, {mensuel} AS mensuel FROM `tabCustomer` WHERE name IN %s", (clients,), as_dict=True)}


def _factures(commandes: tuple) -> dict[str, object]:
    """{commande: date de sa première facture validée (hors avoir)}."""
    if not commandes:
        return {}
    return dict(frappe.db.sql("""
        SELECT i.sales_order, MIN(si.posting_date) FROM `tabSales Invoice Item` i
        JOIN `tabSales Invoice` si ON si.name = i.parent AND si.docstatus = 1 AND si.is_return = 0
        WHERE i.sales_order IN %s GROUP BY i.sales_order""", (commandes,)))


def situations(ventes: list[dict], aujourdhui=None, r: dict | None = None) -> dict[str, dict]:
    """{commande: verdict} pour des ventes livrées ([{"commande", "client", "livree_le"}]). Une vente dont le groupe
    de clients n'a pas de règle n'y figure pas."""
    r = regles() if r is None else r
    if not a_des_regles(r) or not ventes:
        return {}
    from customization_app.rapport_prime import _dettes_ouvertes

    fiches = _clients(tuple({v["client"] for v in ventes if v.get("client")}))
    jugees = [(v, regle_du_groupe(r, (fiches.get(v.get("client")) or {}).get("groupe"))) for v in ventes if v.get("livree_le")]
    jugees = [(v, regle) for v, regle in jugees if regle]
    if not jugees:
        return {}
    noms = tuple({v["commande"] for v, _regle in jugees})
    au_mois = tuple({v["commande"] for v, _regle in jugees if fiches[v["client"]]["mensuel"]})
    factures = _factures(au_mois)
    payes, papiers = _echeancier(noms)
    payes_pieces, papiers_pieces = _pieces(noms, tuple({v["client"] for v, _regle in jugees}),
                                           add_days(min(getdate(v["livree_le"]) for v, _regle in jugees), -AVANCE_JOURS))
    dettes = _dettes_ouvertes()
    out = {}
    for v, regle in jugees:
        c = v["commande"]
        fiche = fiches[v["client"]]
        depart = depart_du_delai(v["livree_le"], fiche["mensuel"], factures.get(c))
        s = juger(regle, depart, payes.get(c, []) + payes_pieces.get(c, []),
                  papiers.get(c, []) + papiers_pieces.get(c, []), dettes.get(c), aujourdhui)
        if s:
            out[c] = dict(s, groupe=fiche["groupe"], jours_dette=regle["jours_dette"], jours_echeance=regle["jours_echeance"],
                          depart=str(depart), mensuel=fiche["mensuel"], facturee=bool(factures.get(c)))
    return out


def ventes_en_dette(aujourdhui=None) -> list[dict]:
    """Toutes les commandes encore en dette aujourd'hui, jugées : [{"commande", "client", "montant", "situation"}].
    Le délai part de la première livraison ; une commande pas encore livrée part de sa date."""
    from customization_app.rapport_prime import _dettes_ouvertes

    dettes = _dettes_ouvertes()
    if not dettes or not a_des_regles():
        return []
    noms = tuple(dettes)
    lignes = frappe.db.sql("""
        SELECT so.name AS commande, so.customer AS client,
               IFNULL((SELECT MIN(dn.posting_date) FROM `tabDelivery Note Item` dni
                       JOIN `tabDelivery Note` dn ON dn.name = dni.parent AND dn.docstatus = 1 AND dn.is_return = 0
                       WHERE dni.against_sales_order = so.name), so.transaction_date) AS livree_le
        FROM `tabSales Order` so WHERE so.name IN %s""", (noms,), as_dict=True)
    verdicts = situations(lignes, aujourdhui)
    return [{"commande": l.commande, "client": l.client, "montant": dettes[l.commande]["montant"],
             "situation": verdicts.get(l.commande)} for l in lignes]


def completer_relance(clients: list[dict]) -> None:
    """Ajoute `hors_regle` ({ventes, retard, montant, impaye}) aux clients de « Relance paiements ». Ne lève jamais :
    une panne de ce contrôle ne doit pas vider la page des relances."""
    try:
        par_client = clients_hors_regle(ventes_en_dette())
    except Exception:
        frappe.log_error(title="Politique de paiement : relance", message=frappe.get_traceback())
        return
    for c in clients or []:
        c["hors_regle"] = par_client.get(c.get("customer"))
