"""Politique de paiement des clients, par groupe de clients (07/12/2026).

Demande : « comment je définis une politique de paiement des clients, et par groupe de clients, pour pouvoir mesurer
ça après dans les primes ». Depuis le 08/12/2026, Compte Pro : 30 jours de dette sans règlement au plus ;
Quincaillerie, Technicien et Pro Grand Rayon : 15 jours. Ensuite la dette doit être réglée ou couverte par un
chèque / une traite reçu. Banque sous 100 jours pour Compte Pro et Quincaillerie, 45 jours pour Technicien et
Pro Grand Rayon, depuis chaque livraison.

LE RÉGLAGE : « Config Prime », onglet « Suivi des paiements », tableau « Politique de paiement » — une ligne par
groupe de clients (une ligne SANS groupe vaut pour tous les autres), avec deux délais comptés depuis la LIVRAISON :
- `jours_dette` : la dette acceptée sans papier. Passé ce délai la vente doit être payée, ou couverte par un chèque /
  une traite reçu ;
- `jours_echeance` : le chèque / la traite doit être entré en banque dans ce délai (0 = pas de règle).
Un groupe sans ligne (et sans ligne « tous les autres ») n'a pas de règle : ses ventes ne sont pas jugées.
DÉPART DU DÉLAI (08/12/2026) : la livraison pour tous les clients, y compris ceux facturés au mois. La date de
facture ou la fin du mois ne repousse jamais ce départ. Chaque solde est rattaché à son BL ; les parts non livrées
et les montants non attribuables sont séparés. Sans livraison retrouvée, aucun délai de livraison n’est calculé.
ESPÈCES : encaissées à leur réception en caisse ; aucun versement bancaire ultérieur n’est requis.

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
from frappe.utils import add_days, cint, date_diff, flt, getdate, nowdate

OK, DELAI, HORS, RETARD = "ok", "delai", "hors", "retard"
SEUIL = 5.0                                   # en dessous, c'est un arrondi, pas une dette (comme fiabilite_paiement)
# Délais validés le 08/12/2026 : (groupe, dette sans papier en jours, entrée en banque en jours).
REGLES_DEFAUT = (("Compte Pro", 15, 90), ("Quincaillerie", 15, 90), ("Technicien", 15, 60), ("Pro Grand Rayon", 15, 60))
BASE_PLAFOND_COMPTE_PRO = 30
# Lignes d'échéancier qui ne sont pas un règlement du client à juger.
MODES_HORS = ("Dette non payée", "Retenue a la source vente", "Avoir client", "Perte de paiement")
PORTEFEUILLES = ("Chèques - A&S", "Traite Bancaire - A&S")       # chèque / traite reçu, pas encore en banque
COMPTES_DETTE = ("Dettes - A&S", "Chèques sans provision - A&S", "Traite Bancaire sans provision - A&S", "Livraison Aramex - A&S")
AVANCE_JOURS = 365                            # un acompte peut précéder la livraison


# ------------------------------------------------------------------ règles pures


def regle_du_groupe(regles: dict | None, groupe: str | None) -> dict | None:
    """Comptant hors B2B. Pour un groupe B2B, sa règle ou le repli B2B configuré."""
    from customization_app.profils_paiement import groupe_comptant, regle_comptant
    if groupe_comptant(groupe):
        return regle_comptant()
    regles = regles or {}
    return (regles.get("groupes") or {}).get(groupe) or regles.get("defaut")


def depart_du_delai(livree_le, mensuel: bool = False, facture_le=None):
    """La livraison est le départ pour tous les clients, même facturés au mois (08/12/2026). PURE.

    `mensuel` et `facture_le` restent acceptés pour les appelants existants, sans décaler le délai.
    Sans livraison, aucune date de départ n'est supposée.
    """
    return getdate(livree_le) if livree_le else None


def regle_du_client(regles: dict | None, client: str | None, groupe: str | None, depart=None) -> dict | None:
    """La règle qui juge une vente de ce client : son ACCORD de paiement s'il en a un (« s'il a fait un autre
    compromis », 07/12/2026), sinon la règle de son groupe. PURE. L'accord vaut pour les ventes dont le délai commence
    au plus tard à sa date de fin (sans date : sans fin) ; après, le client revient à la règle de son groupe."""
    from customization_app.profils_paiement import appliquer_profil

    accord = ((regles or {}).get("accords") or {}).get(client)
    if accord and (not accord.get("valable_jusqu_au") or not depart or getdate(depart) <= getdate(accord["valable_jusqu_au"])):
        return appliquer_profil(dict(accord, accord=True))
    return appliquer_profil(regle_du_groupe(regles, groupe))


def est_papier(mode: str | None) -> bool:
    """Un chèque ou une traite. PURE."""
    m = (mode or "").strip().lower()
    return m.startswith("chèque") or m.startswith("cheque") or m.startswith("traite")


def regle_vente(config, client, groupe, depart, figee):
    if figee is None:
        return regle_du_client(config, client, groupe, depart)
    if figee.get("groupe_avant_grille") or figee.get("parametrage_initial"):
        # Le délai de relance peut être renégocié sur les ventes reprises dans la grille.
        accord = (config.get("accords") or {}).get(client)
        if accord and not accord.get("profil_paiement"):
            actuelle = regle_du_client(config, client, groupe, depart)
            if actuelle and actuelle.get("accord"):
                return actuelle
    return figee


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
    # La date de remise d'Aramex à l'entreprise ne date pas le paiement du client.
    # Les dettes ouvertes ici proviennent des comptes clients (reliquat, rejet).
    if regle.get("aramex"):
        if flt((dette or {}).get("montant")) < flt(seuil):
            return None
        if dette.get("depuis"):
            livree_le = max(getdate(livree_le), getdate(dette["depuis"]))
    if regle.get("profil_paiement"):
        from customization_app.profils_paiement import appliquer_profil
        regle = appliquer_profil(regle)
    jour = getdate(aujourdhui or nowdate())
    if regle.get("type_profil") == "facture":
        # Le BL ne porte ni l'échéance de la facture ni ses encaissements.
        return {"etat": "suivi_facture", "motif": "suivi_facture", "retard": 0,
                "type_profil": "facture", "libelle_profil": regle["libelle_profil"]}
    if regle.get("type_profil") == "tiers":
        if not dette and not reglements and not entrees_banque:
            return None
        from customization_app.echeances_paiement import projeter_tiers
        # Des montants/date de règlement globaux ne reconstituent pas trois échéances par BL.
        return projeter_tiers(regle, livree_le, None, (dette or {}).get("montant"), aujourdhui=jour)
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
    papiers = [p for p in entrees_banque or [] if p[0] and flt(p[1]) >= flt(seuil)]
    if not payes and not papiers:
        return None
    tard = max([date_diff(getdate(j), limite) for j, _m in payes] or [0])
    tard_banque = max([date_diff(getdate(p[0]), limite_banque) for p in papiers] or [0])
    tard_remise = max([date_diff(getdate(p[2]), limite) for p in papiers if len(p) > 2 and p[2]] or [0])
    if tard_remise > max(0, tard, tard_banque):
        return dict(out, etat=RETARD, motif="remise_tardive", retard=tard_remise)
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
        e["montant"] = flt(e["montant"] + flt(s.get("montant_hors", v.get("montant"))), 3)
        e["impaye"] = e["impaye"] or s.get("motif") == "impaye"
    return out


# ------------------------------------------------------------------ lecture


def regles(cfg=None) -> dict:
    """{"groupes": {groupe: règle}, "defaut": règle ou None, "accords": {client: accord}} lu dans « Config Prime »."""
    from customization_app.profils_paiement import appliquer_profil

    out = {"groupes": {}, "defaut": None, "accords": {}}
    if cfg is None:
        if not frappe.db.exists("DocType", "Config Prime") or not frappe.get_meta("Config Prime").has_field("politique_paiement"):
            return out
        cfg = frappe.get_cached_doc("Config Prime")
    for l in cfg.get("politique_paiement") or []:
        regle = {"groupe": l.customer_group or None, "jours_dette": cint(l.jours_dette), "jours_echeance": cint(l.jours_echeance)}
        if l.get("profil_paiement"):
            regle["profil_paiement"] = l.get("profil_paiement")
        regle = appliquer_profil(regle)
        if l.customer_group:
            out["groupes"][l.customer_group] = regle
        else:
            out["defaut"] = regle
    for l in cfg.get("accords_paiement") or []:
        out["accords"][l.customer] = {
            "jours_dette": cint(l.jours_dette), "jours_echeance": cint(l.jours_echeance),
            "valable_jusqu_au": str(l.valable_jusqu_au) if l.valable_jusqu_au else None, "remarque": l.remarque or "",
            "accorde_par": l.accorde_par or "", "accorde_le": str(l.accorde_le) if l.accorde_le else None}
        if l.get("profil_paiement"):
            out["accords"][l.customer]["profil_paiement"] = l.get("profil_paiement")
        out["accords"][l.customer] = appliquer_profil(out["accords"][l.customer])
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


def _pieces(commandes: tuple, clients: tuple, depuis, dates_confirmees=False) -> tuple[dict, dict]:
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
               pe.custom_reception_reglement_le AS remise_confirmee, pe.clearance_date AS banque_confirmee,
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
                banque = max(getdate(r.jour), getdate(r.jour_piece or r.jour))
                if dates_confirmees:
                    papiers[commande].append((r.banque_confirmee or banque, flt(r.montant), r.remise_confirmee))
                else:
                    papiers[commande].append((banque, flt(r.montant), min(getdate(r.jour), getdate(r.jour_piece or r.jour))))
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
    """Lecture historique de suivi : {commande: [(jour, montant)]}.

    Conserve l'appariement d'échéancier et les conventions de dates du suivi
    existant. Ce résultat n'est PAS une preuve datée pour calculer une prime :
    utiliser ``reglements_prime.lire``, qui conserve les justificatifs et signale
    les affectations ou dates incertaines. Aucun changement de dette/plafond ici.
    """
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


def _situation_ventilee(ventilation: dict, fiche: dict, r: dict, aujourdhui=None, accord_commande=None) -> dict:
    """Juger chaque BL, puis résumer sans appliquer le pire délai à toute la dette."""
    lots = {}
    for ligne in ventilation.get("livraisons") or []:
        cle = (ligne["bl"], ligne["jour"])
        lot = lots.setdefault(cle, {"bl": ligne["bl"], "jour": ligne["jour"], "montant": 0.0,
                                    "pieces": [], "natures": [], "methodes": [], "preuves": []})
        if accord_commande and accord_commande.get("aramex") and ligne.get("jour_dette"):
            lot["depuis"] = max(lot.get("depuis", ""), str(ligne["jour_dette"]))
        lot["montant"] += flt(ligne["montant"])
        for source, cible in (("piece", "pieces"), ("nature", "natures"), ("methode", "methodes"), ("preuve", "preuves")):
            if ligne.get(source) and ligne[source] not in lot[cible]:
                lot[cible].append(ligne[source])
    details = []
    # Le seuil historique porte sur la vente : plusieurs petits BL ne doivent pas
    # faire disparaître une dette livrée significative une fois additionnés.
    # La part reconnue sur une commande livrée sans BL daté compte au plafond,
    # jamais pour rendre un petit solde daté artificiellement en retard.
    montant_date = sum(lot["montant"] for lot in lots.values())
    seuil_lot = .001 if flt(montant_date, 3) >= SEUIL else SEUIL
    for lot in sorted(lots.values(), key=lambda l: (l["jour"], l["bl"])):
        lot["montant"] = flt(lot["montant"], 3)
        regle = regle_vente(r, ventilation["client"], fiche.get("groupe"), lot["jour"], accord_commande)
        if regle and regle.get("type_profil") == "tiers":
            from customization_app.echeances_paiement import projeter_tiers
            base = (ventilation.get("bases_echeances") or {}).get(lot["bl"], {})
            s = projeter_tiers(regle, lot["jour"], base.get("montant_initial"), lot["montant"],
                              fiable=base.get("fiable", False) and base.get("jour") == str(lot["jour"]),
                              aujourdhui=aujourdhui or nowdate(), seuil=seuil_lot)
            if any("sans provision" in n.lower() for n in lot["natures"]):
                # Une échéance de paiement n'efface jamais un impayé natif.
                s.update(etat=HORS, motif="impaye", montant_hors=lot["montant"])
        else:
            s = juger(regle, lot["jour"], dette=lot, aujourdhui=aujourdhui, seuil=seuil_lot)
        if s:
            s.update(depart=lot["jour"], jours_dette=regle["jours_dette"], jours_echeance=regle["jours_echeance"],
                     accord=bool(regle.get("accord")))
        details.append(dict(lot, commande=ventilation["commande"], piece=", ".join(lot["pieces"]),
                            nature=", ".join(lot["natures"]), methode="fifo" if "fifo" in lot["methodes"] else (lot["methodes"] or [""])[0],
                            preuve=" ; ".join(lot["preuves"]), situation=s))
    ventilation["livraisons"] = details
    hors = [l for l in details if (l.get("situation") or {}).get("etat") == HORS]
    dans = [l for l in details if (l.get("situation") or {}).get("etat") == DELAI]
    if hors:
        pire = max(hors, key=lambda l: l["situation"]["retard"])
        summary = dict(pire["situation"])
        if any((l["situation"] or {}).get("motif") == "impaye" for l in hors):
            summary["motif"] = "impaye"
    elif flt(ventilation.get("a_rapprocher")) > .001 or any((l.get("situation") or {}).get("etat") == "a_rapprocher" for l in details):
        summary = dict(next((l["situation"] for l in details if (l.get("situation") or {}).get("etat") == "a_rapprocher"), {}))
        summary.update(etat="a_rapprocher", retard=0, motif="a_rapprocher")
    elif flt(ventilation.get("livree_non_datee"), 3) > 0:
        summary = {"etat": "a_verifier", "retard": 0, "motif": "livree_non_datee"}
    elif dans:
        summary = dict(min(dans, key=lambda l: l["situation"]["limite"])["situation"])
    elif any((l.get("situation") or {}).get("etat") == "suivi_facture" for l in details):
        summary = dict(next(l["situation"] for l in details if (l.get("situation") or {}).get("etat") == "suivi_facture"))
    else:
        etat = "a_rapprocher" if flt(ventilation.get("a_rapprocher")) > .009 else "non_livree" if flt(ventilation.get("non_livree")) > .009 else "sous_seuil"
        summary = {"etat": etat, "retard": 0, "motif": etat}
    summary.update(groupe=fiche.get("groupe"), mensuel=fiche.get("mensuel", False),
                   montant_hors=flt(sum((l["situation"] or {}).get("montant_hors", l["montant"]) for l in hors), 3), ventilation=ventilation,
                   accord=any((l.get("situation") or {}).get("accord") for l in details))
    return summary


def dettes_livrees(commandes=None, aujourdhui=None, r=None) -> dict[str, dict]:
    """Ventilation de lecture : livré / non livré / à rapprocher ; aucune écriture de paiement n'est modifiée."""
    from customization_app.dette_livree_lecture import lire_commandes
    from customization_app.dette_livree_moteur import ventiler_commande

    regles_lues = regles() if r is None else r
    donnees = lire_commandes(commandes=commandes, aujourdhui=aujourdhui)
    from customization_app.accord_commande import accords_valides
    accords = accords_valides(donnees)
    fiches = _clients(tuple({d["client"] for d in donnees.values()}))
    out = {}
    for commande, d in donnees.items():
        try:
            ventilation = ventiler_commande(d, aujourdhui=aujourdhui or nowdate())
        except ValueError as exc:
            # Une source incohérente ne doit ni effacer le solde ni inventer sa date.
            from customization_app.rapport_prime import _dettes_ouvertes
            montant = flt((_dettes_ouvertes().get(commande) or {}).get("montant"), 3)
            ventilation = {"commande": commande, "client": d["client"], "total": montant,
                           "livree": 0.0, "livree_non_datee": 0.0, "non_livree": 0.0, "a_rapprocher": montant,
                           "livraisons": [], "affectations_commandes": [],
                           "anomalies": list(d.get("anomalies") or []) + [str(exc)]}
        from customization_app.echeances_paiement import contexte_par_bl
        ventilation["bases_echeances"] = contexte_par_bl(d, ventilation)
        fiche = fiches.get(d["client"], {})
        situation = _situation_ventilee(ventilation, fiche, regles_lues, aujourdhui, accords.get(commande))
        # Un groupe sans règle conserve la ventilation, sans inventer une conformité de délai.
        dates = [lot["jour"] for lot in ventilation.get("livraisons") or []]
        if not flt(ventilation.get("livree_non_datee"), 3) and commande not in accords and not any(regle_du_client(regles_lues, d["client"], fiche.get("groupe"), jour)
                   for jour in dates or [aujourdhui or nowdate()]):
            situation = None
        out[commande] = {"commande": commande, "client": d["client"], "montant": ventilation["livree"],
                         "montant_comptable": ventilation["total"], "situation": situation, "ventilation": ventilation,
                         # Ce qui a été livré sur la commande (BL validés TTC, retours déduits) : le seuil de la règle
                         # « grosse commande → celui qui l'a créée » (relance_responsable, 10/12/2026).
                         "valeur_livree": flt(sum(flt(l.get("montant")) for l in d.get("livraisons") or []), 3)}
    return out


def situations(ventes: list[dict], aujourdhui=None, r: dict | None = None) -> dict[str, dict]:
    """{commande: verdict} pour des ventes livrées ([{"commande", "client", "livree_le"}]). Une vente dont le groupe
    de clients n'a pas de règle n'y figure pas."""
    r = regles() if r is None else r
    if not ventes:
        return {}
    from customization_app.rapport_prime import _dettes_ouvertes

    from customization_app.accord_commande import accords_valides
    accords = accords_valides([v["commande"] for v in ventes if v.get("commande")])
    fiches = _clients(tuple({v["client"] for v in ventes if v.get("client")}))
    ventes = [v for v in ventes if v.get("livree_le") and v.get("client") in fiches]
    # Le point de départ d'abord (il dit si l'accord du client vaut encore pour cette vente), la règle ensuite.
    factures = _factures(tuple({v["commande"] for v in ventes if fiches[v["client"]]["mensuel"]}))
    jugees = []
    for v in ventes:
        fiche = fiches[v["client"]]
        depart = depart_du_delai(v["livree_le"])
        regle = regle_vente(r, v["client"], fiche["groupe"], depart, accords.get(v["commande"]))
        if regle:
            jugees.append((v, regle, depart))
    if not jugees:
        return {}
    noms = tuple({v["commande"] for v, _regle, _depart in jugees})
    payes, papiers = _echeancier(noms)
    payes_pieces, papiers_pieces = _pieces(noms, tuple({v["client"] for v, _regle, _depart in jugees}),
                                           add_days(min(getdate(v["livree_le"]) for v, _regle, _depart in jugees), -AVANCE_JOURS),
                                           dates_confirmees=True)
    dettes = _dettes_ouvertes()
    ouvertes = tuple(v["commande"] for v, _regle, _depart in jugees if v["commande"] in dettes)
    ventilees = dettes_livrees(ouvertes, aujourdhui, r) if ouvertes else {}
    out = {}
    for v, regle, depart in jugees:
        c = v["commande"]
        fiche = fiches[v["client"]]
        if c in ventilees:
            if ventilees[c]["situation"]:
                out[c] = ventilees[c]["situation"]
            continue
        s = juger(regle, depart, payes.get(c, []) + payes_pieces.get(c, []),
                  papiers.get(c, []) + papiers_pieces.get(c, []), dettes.get(c), aujourdhui)
        if s:
            out[c] = dict(s, groupe=fiche["groupe"], jours_dette=regle["jours_dette"], jours_echeance=regle["jours_echeance"],
                          depart=str(depart), mensuel=fiche["mensuel"], facturee=bool(factures.get(c)),
                          accord=bool(regle.get("accord")))
    return out


def ventes_en_dette(aujourdhui=None) -> list[dict]:
    """Soldes ouverts livrés ; seuls les BL datés peuvent être jugés sur leur délai."""
    return list(dettes_livrees(aujourdhui=aujourdhui).values())


def completer_relance(clients: list[dict]) -> None:
    """Ajoute aux clients de « Relance paiements » : `hors_regle` ({ventes, retard, montant, impaye}), `accord` (son
    accord de paiement, avec `actif`) et `regle_groupe` (les délais de son groupe, pour préremplir un accord). Ne lève
    jamais : une panne de ce contrôle ne doit pas vider la page des relances."""
    try:
        r = regles()
        ventes = ventes_en_dette()
        par_client = clients_hors_regle(ventes)
        ventilations = {}
        for vente in ventes:
            v = vente["ventilation"]
            e = ventilations.setdefault(vente["client"], {"total": 0.0, "livree": 0.0, "livree_non_datee": 0.0,
                "non_livree": 0.0, "a_rapprocher": 0.0, "livraisons": [], "affectations_commandes": [], "anomalies": [],
                "commandes": []})
            for k in ("total", "livree", "livree_non_datee", "non_livree", "a_rapprocher"):
                e[k] = flt(e[k] + flt(v.get(k)), 3)
            # Par commande : qui relance quoi (relance_responsable.repartir) et ce qui n'est pas livré.
            e["commandes"].append({"commande": vente["commande"], "livree": flt(v.get("livree"), 3),
                                   "non_livree": flt(v.get("non_livree"), 3), "a_rapprocher": flt(v.get("a_rapprocher"), 3),
                                   "valeur_livree": flt(vente.get("valeur_livree"), 3)})
            e["livraisons"].extend(v.get("livraisons") or [])
            e["affectations_commandes"].extend(v.get("affectations_commandes") or [])
            e["anomalies"].extend(x for x in v.get("anomalies") or [] if x not in e["anomalies"])
        fiches = _clients(tuple({c["customer"] for c in clients or [] if c.get("customer")}))
        jour = getdate(nowdate())
    except Exception:
        frappe.log_error(title="Politique de paiement : relance", message=frappe.get_traceback())
        return
    for c in clients or []:
        c["hors_regle"] = par_client.get(c.get("customer"))
        v = ventilations.get(c.get("customer"), {"total": 0.0, "livree": 0.0, "livree_non_datee": 0.0,
            "non_livree": 0.0, "a_rapprocher": 0.0, "livraisons": [], "affectations_commandes": [], "anomalies": []})
        # Certaines pièces du solde client ne sont rattachées à aucune commande : elles restent visibles.
        ecart = flt(flt(c.get("total", v["total"])) - v["total"], 3)
        if ecart > .001:
            v["a_rapprocher"] = flt(v["a_rapprocher"] + ecart, 3)
            v["total"] = flt(v["total"] + ecart, 3)
            v["anomalies"].append("Solde client sans commande identifiable : à rapprocher.")
        elif ecart < -.001:
            # Un crédit non affecté peut réduire le solde client sans identifier le BL soldé.
            # Le répartir arbitrairement fabriquerait une ancienneté et un montant à relancer.
            v = {"total": flt(c["total"], 3), "livree": 0.0, "livree_non_datee": 0.0, "non_livree": 0.0,
                 "a_rapprocher": flt(c["total"], 3), "livraisons": [], "affectations_commandes": [],
                 "anomalies": list(v["anomalies"]) + ["Solde des commandes supérieur au solde client : crédits à rapprocher."]}
            c["hors_regle"] = None
        c["dette_livree"] = v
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
    ligne.profil_paiement = ""  # Cet ancien formulaire choisit explicitement des délais numériques.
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
