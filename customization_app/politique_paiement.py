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
COMMANDE FACTURÉE : la dette et son règlement passent sur la FACTURE. La pièce garde le plus souvent la commande
d'origine (`custom_source_sales_order`, ou son numéro dans la remarque) ; une facture d'une seule commande ne laisse
aucun doute. Reste la facture de plusieurs commandes payée sans commande notée : le paiement du même montant que la
dette d'une commande est le sien ; les autres (le chèque du mois) valent pour les commandes de cette facture dont la
dette était passée sur la facture (échéancier resté sur « Dette non payée »), voir `repartir_sur_facture`. Une commande
soldée par une écriture de journal (compensation avec un partenaire) est payée le jour de l'écriture.
LIMITE CONNUE : le jour où le client REMET un chèque / une traite n'est pas saisi de façon sûre (la ligne de
l'échéancier porte tantôt ce jour, tantôt l'échéance). Un chèque / une traite est donc jugé sur le seul délai de
banque, pas sur « remis dans les 15 jours ». Et une vente dont on ne retrouve aucun règlement n'est PAS jugée.

LE VERDICT (`juger`, PURE) :
- « ok »     : payée dans la règle ;
- « delai »  : encore en dette, mais dans le délai ;
- « hors »   : encore en dette après le délai, ou chèque / traite revenu impayé — à relancer en premier ;
- « retard » : soldée aujourd'hui, mais payée après le délai (ou chèque / traite entré en banque trop tard).
Un reste de moins de `SEUIL` dinars (timbre, arrondi) ne met pas une vente hors règle.

ACCORD DE PAIEMENT D'UN CLIENT (« s'il a fait un autre compromis ») : tableau « Accords de paiement » du même onglet,
posé aussi depuis « Relance paiements » (`accorder` / `retirer_accord`, réservés à qui règle Config Prime). Les délais
de l'accord passent AVANT la règle du groupe, pour les ventes dont le délai commence au plus tard à sa date de fin ;
un client d'un groupe sans règle est jugé sur son accord. `regle_du_client` (PURE).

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


def regle_du_client(regles: dict | None, client: str | None, groupe: str | None, depart=None) -> dict | None:
    """La règle qui juge une vente de ce client : son ACCORD de paiement s'il en a un (« s'il a fait un autre
    compromis », 07/12/2026), sinon la règle de son groupe. PURE. L'accord vaut pour les ventes dont le délai commence
    au plus tard à sa date de fin (sans date : sans fin) ; après, le client revient à la règle de son groupe."""
    accord = ((regles or {}).get("accords") or {}).get(client)
    if accord and (not accord.get("valable_jusqu_au") or not depart or getdate(depart) <= getdate(accord["valable_jusqu_au"])):
        return dict(accord, accord=True)
    return regle_du_groupe(regles, groupe)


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
    """{"groupes": {groupe: règle}, "defaut": règle ou None, "accords": {client: accord}} lu dans « Config Prime »."""
    out = {"groupes": {}, "defaut": None, "accords": {}}
    if not frappe.db.exists("DocType", "Config Prime") or not frappe.get_meta("Config Prime").has_field("politique_paiement"):
        return out
    cfg = frappe.get_cached_doc("Config Prime")
    for l in cfg.get("politique_paiement") or []:
        regle = {"groupe": l.customer_group or None, "jours_dette": cint(l.jours_dette), "jours_echeance": cint(l.jours_echeance)}
        if l.customer_group:
            out["groupes"][l.customer_group] = regle
        else:
            out["defaut"] = regle
    for l in cfg.get("accords_paiement") or []:
        out["accords"][l.customer] = {
            "jours_dette": cint(l.jours_dette), "jours_echeance": cint(l.jours_echeance),
            "valable_jusqu_au": str(l.valable_jusqu_au) if l.valable_jusqu_au else None, "remarque": l.remarque or "",
            "accorde_par": l.accorde_par or "", "accorde_le": str(l.accorde_le) if l.accorde_le else None}
    return out


def a_des_regles(r: dict | None = None) -> bool:
    r = regles() if r is None else r
    return bool(r.get("groupes") or r.get("defaut") or r.get("accords"))


def repartir_sur_facture(pieces, dettes: dict, tolerance: float = 0.05) -> dict:
    """À quelles commandes reviennent les paiements d'une FACTURE de plusieurs commandes, quand la pièce ne dit pas
    laquelle elle règle. PURE.

    pieces : [(clé, montant)] dans l'ordre des jours ; dettes : {commande: montant de sa dette passée sur la facture}.
    → {clé: [commandes]}. Un paiement du MÊME montant que la dette d'une commande est le sien, et cette commande est
    alors réglée (à montants égaux : la plus ancienne commande d'abord). Les autres paiements — le chèque du mois, un
    acompte — valent pour toutes les commandes qui restent. Une commande de la facture absente de `dettes` a été
    réglée sur elle-même : ces paiements ne la concernent pas."""
    reste = dict(dettes or {})
    out, libres = {}, []
    for cle, montant in pieces or []:
        egales = sorted(c for c, d in reste.items() if abs(flt(d) - flt(montant)) <= flt(tolerance))
        if egales:
            out[cle] = [egales[0]]
            reste.pop(egales[0])
        else:
            libres.append(cle)
    for cle in libres:
        out[cle] = sorted(reste)
    return out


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
    la FACTURE : elle revient alors à sa commande d'origine (`commande_d_une_dette`) ou, faute de la connaître, aux
    commandes de cette facture dont la dette était passée sur la facture (`repartir_sur_facture`). Les écritures de
    journal qui soldent une commande ou une facture comptent comme un règlement en espèces."""
    from customization_app.rapport_prime import COMPTE_PERTE, commande_d_une_dette

    payes, papiers = defaultdict(list), defaultdict(list)
    if not commandes or not clients:
        return payes, papiers
    pertes = tuple(frappe.get_all("Account", filters={"account_name": COMPTE_PERTE}, pluck="name")) or ("",)
    exclus = tuple(set(PORTEFEUILLES) | set(COMPTES_DETTE) | set(pertes)) or ("",)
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
    ecritures = frappe.db.sql("""
        SELECT a.reference_type AS dt, a.reference_name AS dn, je.posting_date AS jour, a.credit AS montant
        FROM `tabJournal Entry Account` a
        JOIN `tabJournal Entry` je ON je.name = a.parent
        WHERE je.docstatus = 1 AND je.voucher_type != 'Credit Note' AND je.posting_date >= %(depuis)s
          AND a.party_type = 'Customer' AND a.party IN %(clients)s AND a.credit > 0
          AND a.reference_type IN ('Sales Order', 'Sales Invoice')
          AND NOT EXISTS (SELECT 1 FROM `tabJournal Entry Account` p WHERE p.parent = a.parent AND p.account IN %(pertes)s)
    """, {"clients": clients, "depuis": depuis, "pertes": pertes}, as_dict=True)
    factures = tuple({r.dn for r in rows + ecritures if r.dt == "Sales Invoice"})
    commandes_facture = defaultdict(list)
    if factures:
        for f in frappe.db.sql("""
            SELECT DISTINCT parent, sales_order FROM `tabSales Invoice Item`
            WHERE parent IN %s AND IFNULL(sales_order, '') != ''""", (factures,), as_dict=True):
            commandes_facture[f.parent].append(f.sales_order)
    voulues = set(commandes)
    # RÉGLÉ PAR UNE ÉCRITURE (compensation avec un partenaire, compte en devises…) : même jour, même poids qu'un
    # règlement en espèces. Ni l'avoir, ni la perte de non paiement : ce ne sont pas des paiements.
    rows = sorted(list(rows) + list(ecritures), key=lambda r: (getdate(r.jour), r.get("piece") or ""))
    # PAIEMENT PORTÉ PAR LA FACTURE (« il y a des commandes liées à des factures, le paiement devient lié à une
    # facture », 07/12/2026). La pièce qui paie une facture garde le plus souvent sa commande d'origine. Sinon, sur une
    # facture de plusieurs commandes, elle se répartit (`repartir_sur_facture`) entre les commandes dont la dette est
    # « passée sur la facture » : celles dont l'échéancier porte encore une ligne « Dette non payée » (la caisse ne l'a
    # pas réécrite, puisque le règlement s'est fait sur la facture).
    designee, sans_commande = {}, defaultdict(list)
    for i, r in enumerate(rows):
        designee[i] = r.dn if r.dt == "Sales Order" else commande_d_une_dette(r.get("source"), r.get("remarque"), commandes_facture.get(r.dn))
        if not designee[i]:
            sans_commande[r.dn].append((i, flt(r.montant)))
    reparties = {}
    if sans_commande:
        de_ces_factures = tuple({c for f in sans_commande for c in commandes_facture.get(f) or []}) or ("",)
        sur_facture = dict(frappe.db.sql("""
            SELECT parent, SUM(payment_amount) FROM `tabPayment Schedule`
            WHERE parenttype = 'Sales Order' AND parent IN %s AND mode_of_payment = 'Dette non payée'
            GROUP BY parent HAVING SUM(payment_amount) >= %s""", (de_ces_factures, SEUIL)))
        for f, pieces in sans_commande.items():
            reparties.update(repartir_sur_facture(pieces, {c: sur_facture[c] for c in commandes_facture.get(f) or [] if c in sur_facture}))
    for i, r in enumerate(rows):
        for commande in ([designee[i]] if designee[i] else reparties.get(i) or []):
            if commande not in voulues:
                continue
            if est_papier(r.get("mode")):
                # (jour d'entrée en banque, montant, jour où le papier a été REÇU)
                papiers[commande].append((max(getdate(r.jour), getdate(r.jour_piece or r.jour)), flt(r.montant),
                                          min(getdate(r.jour), getdate(r.jour_piece or r.jour))))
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


def apparier(echeancier, pieces, tolerance: float = 0.01) -> list:
    """PURE. Les règlements d'une commande, sans les compter deux fois : [(jour, montant)] dans l'ordre des jours.

    echeancier : les lignes réglées de l'échéancier de la commande ; pieces : les pièces de paiement retrouvées. Un
    même règlement est souvent des deux côtés (la caisse réécrit l'échéancier ET crée la pièce), parfois à un jour
    d'écart : une ligne de l'échéancier du même montant qu'une pièce est cette pièce — on garde le jour de la pièce
    (c'est elle qui dit quand l'argent est arrivé). Les lignes sans pièce restent, à leur jour."""
    restes = sorted((getdate(j), flt(m)) for j, m in echeancier or [] if j)
    out = []
    for j, m in sorted((getdate(j), flt(m)) for j, m in pieces or [] if j):
        egale = next((i for i, (_jj, mm) in enumerate(restes) if abs(mm - m) <= flt(tolerance)), None)
        if egale is not None:
            restes.pop(egale)
        out.append((j, m))
    return sorted(out + restes)


def reglements_par_commande(commandes: tuple, clients: tuple, depuis, seuil: float = SEUIL) -> dict[str, list]:
    """{commande: [(jour, montant)]} : chaque règlement retrouvé, une seule fois (`apparier`), pour la prime qui suit
    l'argent reçu. Un chèque / une traite compte le jour où il est REÇU (« reçu vaut payé »), pas le jour de sa
    banque. Les lignes de moins de `seuil` dinars (timbre, arrondi) ne comptent pas. Une commande sans règlement
    retrouvé n'y figure pas."""
    if not commandes:
        return {}
    payes, papiers = _echeancier(commandes)
    payes_pieces, papiers_pieces = _pieces(commandes, clients, depuis)
    out = {}
    for c in commandes:
        pieces = payes_pieces.get(c, []) + [(recu, m) for _j, m, recu in papiers_pieces.get(c, [])]
        reglements = [(j, m) for j, m in apparier(payes.get(c, []) + papiers.get(c, []), pieces) if flt(m) >= flt(seuil)]
        if reglements:
            out[c] = reglements
    return out


def derniers_reglements(commandes: tuple, clients: tuple, depuis, seuil: float = SEUIL) -> dict[str, object]:
    """{commande: jour de son DERNIER règlement} (voir `reglements_par_commande`)."""
    return {c: max(j for j, _m in r) for c, r in reglements_par_commande(commandes, clients, depuis, seuil).items()}


def situations(ventes: list[dict], aujourdhui=None, r: dict | None = None) -> dict[str, dict]:
    """{commande: verdict} pour des ventes livrées ([{"commande", "client", "livree_le"}]). Une vente dont le groupe
    de clients n'a pas de règle n'y figure pas."""
    r = regles() if r is None else r
    if not a_des_regles(r) or not ventes:
        return {}
    from customization_app.rapport_prime import _dettes_ouvertes

    fiches = _clients(tuple({v["client"] for v in ventes if v.get("client")}))
    ventes = [v for v in ventes if v.get("livree_le") and v.get("client") in fiches]
    # Le point de départ d'abord (il dit si l'accord du client vaut encore pour cette vente), la règle ensuite.
    factures = _factures(tuple({v["commande"] for v in ventes if fiches[v["client"]]["mensuel"]}))
    jugees = []
    for v in ventes:
        fiche = fiches[v["client"]]
        depart = depart_du_delai(v["livree_le"], fiche["mensuel"], factures.get(v["commande"]))
        regle = regle_du_client(r, v["client"], fiche["groupe"], depart)
        if regle:
            jugees.append((v, regle, depart))
    if not jugees:
        return {}
    noms = tuple({v["commande"] for v, _regle, _depart in jugees})
    payes, papiers = _echeancier(noms)
    payes_pieces, papiers_pieces = _pieces(noms, tuple({v["client"] for v, _regle, _depart in jugees}),
                                           add_days(min(getdate(v["livree_le"]) for v, _regle, _depart in jugees), -AVANCE_JOURS))
    dettes = _dettes_ouvertes()
    out = {}
    for v, regle, depart in jugees:
        c = v["commande"]
        fiche = fiches[v["client"]]
        s = juger(regle, depart, payes.get(c, []) + payes_pieces.get(c, []),
                  papiers.get(c, []) + [(j, m) for j, m, _recu in papiers_pieces.get(c, [])], dettes.get(c), aujourdhui)
        if s:
            out[c] = dict(s, groupe=fiche["groupe"], jours_dette=regle["jours_dette"], jours_echeance=regle["jours_echeance"],
                          depart=str(depart), mensuel=fiche["mensuel"], facturee=bool(factures.get(c)),
                          accord=bool(regle.get("accord")))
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
    """Ajoute aux clients de « Relance paiements » : `hors_regle` ({ventes, retard, montant, impaye}), `accord` (son
    accord de paiement, avec `actif`) et `regle_groupe` (les délais de son groupe, pour préremplir un accord). Ne lève
    jamais : une panne de ce contrôle ne doit pas vider la page des relances."""
    try:
        r = regles()
        par_client = clients_hors_regle(ventes_en_dette())
        fiches = _clients(tuple({c["customer"] for c in clients or [] if c.get("customer")}))
        jour = getdate(nowdate())
    except Exception:
        frappe.log_error(title="Politique de paiement : relance", message=frappe.get_traceback())
        return
    for c in clients or []:
        c["hors_regle"] = par_client.get(c.get("customer"))
        accord = r["accords"].get(c.get("customer"))
        c["accord"] = dict(accord, actif=not accord.get("valable_jusqu_au") or getdate(accord["valable_jusqu_au"]) >= jour) if accord else None
        c["regle_groupe"] = regle_du_groupe(r, (fiches.get(c.get("customer")) or {}).get("groupe"))


# ------------------------------------------------------------------ accord de paiement d'un client


def _verifier_droit_accord():
    from customization_app import relance_responsable

    if not relance_responsable.peut_affecter():
        frappe.throw("Un accord de paiement se pose par la direction (ou le rôle Banque).", frappe.PermissionError)


@frappe.whitelist()
def accorder(customer, jours_dette, jours_echeance=0, valable_jusqu_au=None, remarque=None):
    """Pose ou remplace l'accord de paiement d'un client (ses délais passent avant la règle de son groupe)."""
    _verifier_droit_accord()
    if not customer or not frappe.db.exists("Customer", customer):
        frappe.throw("Client introuvable.")
    if not (remarque or "").strip():
        frappe.throw("Écrivez en une phrase ce qui a été convenu avec le client.")
    cfg = frappe.get_doc("Config Prime")
    ligne = next((l for l in cfg.get("accords_paiement") or [] if l.customer == customer), None) or cfg.append("accords_paiement", {"customer": customer})
    ligne.jours_dette, ligne.jours_echeance = cint(jours_dette), cint(jours_echeance)
    ligne.valable_jusqu_au = getdate(valable_jusqu_au) if valable_jusqu_au else None
    ligne.remarque = (remarque or "").strip()
    ligne.accorde_par, ligne.accorde_le = frappe.utils.get_fullname(frappe.session.user), nowdate()
    cfg.save()
    frappe.flags.pop("_prime_dettes", None)
    return regles()["accords"].get(customer)


@frappe.whitelist()
def retirer_accord(customer):
    """Retire l'accord : le client revient à la règle de son groupe."""
    _verifier_droit_accord()
    cfg = frappe.get_doc("Config Prime")
    reste = [l for l in cfg.get("accords_paiement") or [] if l.customer != customer]
    if len(reste) != len(cfg.get("accords_paiement") or []):
        cfg.set("accords_paiement", reste)
        cfg.save()
    return True
