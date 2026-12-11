"""Passer la dette d'un client en perte de non paiement, depuis Relance paiements (11/12/2026).

SA DEMANDE
----------
Tarak El Abed devait 632 DT sur cinq commandes livrées et jamais payées. La direction a décidé de ne plus
les attendre : « je dois mettre sa dette en perte de non paiement […] ajoute un bouton à moi seulement depuis
le suivi de dette […] avec un choix : cela impacte ou pas son profil de paiement […] et cela pour tous les
clients ».

CE QUE FAIT LE BOUTON
---------------------
Pour chaque dette choisie (pièce « Dette non payée » portée au compte « Dettes - A&S ») :

1. la pièce de dette est remplacée par la même pièce en mode « Perte de paiement », portée au compte
   « Perte de non paiement - A&S », datée du jour de la décision — même montant, mêmes commandes ou factures.
   La pièce de dette, annulée, est ensuite SUPPRIMÉE (sa demande du 11/12/2026, comme le fait le Server Script
   de régénération) : il ne reste pas de dette annulée dans la liste des paiements du client ;
2. la ligne de l'échéancier de la commande suit (mode et date), avec l'empreinte qu'attend le Server Script
   « re-generate payment after sales order » : il laisse donc la pièce en place à la prochaine modification ;
3. la décision est écrite dans le journal « Perte Dette Client » : qui, quand, pourquoi, et SURTOUT si la
   perte compte ou non dans le profil de paiement du client.

C'est le mode de perte que la maison utilise déjà (livraison partielle, 38 pièces) : la caisse, les primes
et les plafonds le connaissent. On ne passe PAS par l'enregistrement de la commande : sur une commande
facturée dont un règlement est en banque, le Server Script ignore la modification (essai du 11/12/2026).

CE QUE CE MODULE NE DÉCIDE PAS
------------------------------
Le badge de paiement se calcule dans `badge_compte_pro`. Il lit `decisions()` : « ne compte pas » = la perte
est un ajustement neutre (ni doute, ni incident, ni dette) ; « compte » = le client n'a pas payé.

Réservé à la direction (`fiabilite_paiement.est_direction`) : contrôle refait côté serveur à chaque geste.
"""
from __future__ import annotations

import hashlib

import frappe
from frappe.utils import flt, getdate, now_datetime, nowdate

MODE_DETTE = "Dette non payée"
MODE_PERTE = "Perte de paiement"
COMPTE_DETTE = "Dettes - A&S"
COMPTE_PERTE = "Perte de non paiement - A&S"
JOURNAL = "Perte Dette Client"
TOLERANCE = 0.005


# ── Fonctions pures ──────────────────────────────────────────────────────────

def empreinte(montant, mode, banque, numero, echeance) -> str:
    """L'empreinte d'une ligne d'échéancier, calculée comme `row_fingerprint` du Server Script
    « re-generate payment after sales order ». Tant qu'elle est égale à celle de la pièce, le script
    laisse la pièce en place."""
    source = "|".join([
        "%.3f" % flt(montant, 3),
        mode or "",
        banque or "",
        numero or "",
        str(getdate(echeance)) if echeance else "",
    ])
    return hashlib.sha256(source.encode()).hexdigest()


def refus(piece: dict | None, client: str, mode: str = MODE_DETTE, compte: str = COMPTE_DETTE) -> str | None:
    """Pourquoi cette pièce ne peut pas changer de nature — None quand elle le peut."""
    if not piece:
        return "pièce introuvable"
    if piece.get("docstatus") != 1:
        return "la pièce n'est plus validée"
    if piece.get("payment_type") != "Receive" or piece.get("party_type") != "Customer":
        return "ce n'est pas un règlement de client"
    if piece.get("party") != client:
        return "cette pièce appartient à un autre client"
    if piece.get("mode_of_payment") != mode:
        if mode == MODE_DETTE:
            return ("ce n'est pas une dette de commande (%s) : un chèque ou une traite impayé se passe en perte "
                    "par « Régulariser »" % (piece.get("mode_of_payment") or "sans mode"))
        return "la pièce n'est plus en « %s »" % mode
    if piece.get("paid_to") != compte:
        return "la pièce est portée au compte « %s », pas « %s »" % (piece.get("paid_to"), compte)
    if flt(piece.get("paid_amount"), 3) <= TOLERANCE:
        return "montant nul"
    return None


def ligne_a_suivre(lignes: list, uid: str | None, montant: float, mode: str) -> tuple[dict | None, str | None]:
    """La ligne d'échéancier qui porte cette pièce : (ligne, None) ou (None, raison).

    Avec l'identifiant de ligne que la pièce mémorise, c'est celle-là et aucune autre. Sans lui (pièces
    d'avant l'identifiant), on n'accepte que l'évidence : UNE seule ligne de ce mode et de ce montant."""
    montant = flt(montant, 3)

    def convient(l):
        return l.get("mode_of_payment") == mode and abs(flt(l.get("payment_amount"), 3) - montant) < TOLERANCE

    if uid:
        visees = [l for l in lignes if l.get("custom_row_uid") == uid]
        if len(visees) != 1:
            return None, "la ligne d'échéancier de cette pièce est introuvable"
        if not convient(visees[0]):
            return None, ("la ligne d'échéancier ne porte plus « %s » de %.3f : à rectifier à la main"
                          % (mode, montant))
        return visees[0], None
    candidates = [l for l in lignes if convient(l)]
    if len(candidates) == 1:
        return candidates[0], None
    if not candidates:
        return None, "aucune ligne « %s » de %.3f dans l'échéancier de la commande" % (mode, montant)
    return None, "plusieurs lignes « %s » de %.3f dans l'échéancier : à rectifier à la main" % (mode, montant)


def remarque(ancienne: str | None, texte: str) -> str:
    return ("%s\n%s" % ((ancienne or "").rstrip(), texte)).strip()


def resume_pertes(lignes: list) -> dict:
    """{montant, nombre} d'une liste de décisions."""
    return {"montant": flt(sum(flt(l.get("montant"), 3) for l in lignes or []), 3), "nombre": len(lignes or [])}


# ── Accès base ───────────────────────────────────────────────────────────────

def peut(utilisateur: str | None = None) -> bool:
    from customization_app.fiabilite_paiement import est_direction
    return est_direction(utilisateur)


def _exiger_direction():
    if not peut():
        frappe.throw("Seule la direction peut passer une dette en perte de non paiement.", frappe.PermissionError)


def _liste(valeur) -> list:
    if isinstance(valeur, str):
        valeur = frappe.parse_json(valeur) if valeur.strip().startswith("[") else [valeur]
    return [v for v in (valeur or []) if v]


def _piece(nom: str) -> dict | None:
    champs = ["name", "docstatus", "payment_type", "party_type", "party", "mode_of_payment", "paid_to",
              "paid_amount", "posting_date", "reference_no", "custom_source_sales_order", "custom_source_row_uid"]
    return frappe.db.get_value("Payment Entry", nom, champs, as_dict=True)


def _references(nom: str) -> list:
    return frappe.get_all("Payment Entry Reference", filters={"parent": nom, "parenttype": "Payment Entry"},
                          fields=["reference_doctype", "reference_name", "allocated_amount"], order_by="idx",
                          limit_page_length=0)


def _commandes(piece: dict, references: list) -> list:
    """Les commandes dont l'échéancier porte cette pièce, la plus probable d'abord."""
    vues = []

    def ajouter(nom):
        if nom and nom not in vues and frappe.db.exists("Sales Order", nom):
            vues.append(nom)

    ajouter(piece.get("custom_source_sales_order"))
    ajouter((piece.get("reference_no") or "").strip())
    factures = []
    for r in references:
        if r.reference_doctype == "Sales Order":
            ajouter(r.reference_name)
        elif r.reference_doctype == "Sales Invoice":
            factures.append(r.reference_name)
    if factures:
        for nom in frappe.get_all("Sales Invoice Item", filters={"parent": ["in", factures], "sales_order": ["is", "set"]},
                                  pluck="sales_order", distinct=True, order_by="sales_order"):
            ajouter(nom)
    return vues


def _lignes(commande: str) -> list:
    return frappe.get_all(
        "Payment Schedule", filters={"parent": commande, "parenttype": "Sales Order"},
        fields=["name", "idx", "due_date", "mode_of_payment", "payment_amount", "custom_row_uid", "custom_banque",
                "`custom__n_chèque__transaction` as numero", "description"],
        order_by="idx", limit_page_length=0)


def _ligne(piece: dict, references: list, mode: str) -> tuple[str | None, dict | None, str | None]:
    """(commande, ligne, raison) — la ligne d'échéancier que cette pièce règle."""
    commandes = _commandes(piece, references)
    if not commandes:
        return None, None, "la pièce ne porte aucune commande"
    uid = piece.get("custom_source_row_uid")
    raison = None
    for commande in commandes:
        ligne, raison = ligne_a_suivre(_lignes(commande), uid, piece.get("paid_amount"), mode)
        if ligne:
            return commande, ligne, None
        if uid and commande == piece.get("custom_source_sales_order"):
            break
    return commandes[0], None, raison


def _decrire(nom: str, client: str, mode: str = MODE_DETTE, compte: str = COMPTE_DETTE) -> dict:
    """Une pièce telle que la fenêtre la montre, avec ce qui empêcherait de la changer."""
    piece = _piece(nom)
    raison = refus(piece, client, mode, compte)
    out = {"piece": nom, "ok": not raison, "raison": raison, "montant": flt((piece or {}).get("paid_amount"), 3),
           "date": str((piece or {}).get("posting_date") or ""), "sur": [], "commande": None}
    if not piece:
        return out
    references = _references(nom)
    out["sur"] = [{"doctype": r.reference_doctype, "name": r.reference_name} for r in references]
    if raison:
        return out
    commande, ligne, raison = _ligne(piece, references, mode)
    out["commande"] = commande
    if not ligne:
        out.update(ok=False, raison=raison)
    return out


def _changer(nom: str, client: str, depuis: tuple, vers: tuple, jour, note: str) -> dict:
    """Remplace la pièce `nom` (mode, compte = `depuis`) par la même en (mode, compte = `vers`), datée `jour`,
    et aligne la ligne d'échéancier. Lève à la moindre incohérence : rien n'est fait à moitié (la requête
    entière est annulée)."""
    piece = _piece(nom)
    raison = refus(piece, client, *depuis)
    if raison:
        frappe.throw("%s : %s" % (nom, raison))
    references = _references(nom)
    commande, ligne, raison = _ligne(piece, references, depuis[0])
    if not ligne:
        frappe.throw("%s : %s" % (nom, raison))

    original = frappe.get_doc("Payment Entry", nom)
    copie = frappe.copy_doc(original)
    copie.mode_of_payment, copie.paid_to = vers
    copie.posting_date = jour
    copie.reference_date = jour
    copie.remarks = remarque(original.remarks, note)
    copie.custom_remarks = 1
    # Un compte de charge exige un centre de coût ; la pièce de dette n'en porte pas toujours.
    copie.cost_center = copie.get("cost_center") or frappe.get_cached_value("Company", copie.company, "cost_center")
    copie.custom_source_sales_order = commande
    copie.custom_source_row_uid = ligne.get("custom_row_uid") or original.get("custom_source_row_uid")
    copie.custom_source_fingerprint = empreinte(ligne.payment_amount, vers[0], ligne.custom_banque, ligne.numero, jour)

    original.flags.ignore_permissions = True       # contrôle fait : direction seulement
    original.cancel()
    copie.flags.ignore_permissions = True
    copie.insert(ignore_permissions=True)
    copie.submit()

    frappe.db.set_value("Payment Schedule", ligne.name,
                        {"mode_of_payment": vers[0], "due_date": jour, "description": note[:140]},
                        update_modified=False)
    return {"ancienne": nom, "nouvelle": copie.name, "commande": commande, "ligne": ligne.name,
            "ligne_uid": copie.custom_source_row_uid, "montant": flt(copie.paid_amount, 3),
            "date_ancienne": str(original.posting_date), "sur": [(r.reference_doctype, r.reference_name) for r in references]}


def _supprimer(nom: str) -> dict:
    """Supprime la pièce annulée qu'une autre vient de remplacer. -> {supprime, raison}.

    Jamais `force` : Frappe refuse de supprimer un document encore référencé ailleurs, et ce refus protège.
    Quand il tombe, la pièce reste annulée (elle ne compte nulle part) et on dit pourquoi."""
    if frappe.db.get_value("Payment Entry", nom, "docstatus") != 2:
        return {"supprime": False, "raison": "la pièce n'est pas annulée"}
    try:
        frappe.delete_doc("Payment Entry", nom, ignore_permissions=True)
        return {"supprime": True, "raison": None}
    except Exception as e:  # noqa: BLE001
        frappe.log_error(title="Perte de dette : pièce annulée conservée", message="%s : %s" % (nom, str(e)[:1000]))
        return {"supprime": False, "raison": str(e)[:200]}


def _recalculer_badge(client: str):
    """Le badge suit tout de suite. Un échec ici ne doit pas défaire une écriture juste."""
    try:
        from customization_app import badges_client
        badges_client.recalculer_paiement(clients=[client])
    except Exception:  # noqa: BLE001
        frappe.log_error(title="Perte de dette : badge non recalculé", message=frappe.get_traceback()[:2000])


# ── Gestes de la page ────────────────────────────────────────────────────────

@frappe.whitelist()
def apercu(client, pieces=None):
    """Ce que la fenêtre montre avant de confirmer : les dettes choisies, et celles qu'on ne peut pas passer."""
    _exiger_direction()
    lignes = [_decrire(nom, client) for nom in _liste(pieces)]
    bonnes = [l for l in lignes if l["ok"]]
    return {"client": client, "nom_client": frappe.db.get_value("Customer", client, "customer_name") or client,
            "dettes": bonnes, "ecartees": [l for l in lignes if not l["ok"]],
            "total": flt(sum(l["montant"] for l in bonnes), 3)}


@frappe.whitelist()
def passer_en_perte(client, pieces, impact, motif):
    """Passe les dettes choisies en perte de non paiement. `impact` : 1 = la perte compte dans le profil de
    paiement du client, 0 = elle n'y compte pas. Tout ou rien."""
    _exiger_direction()
    pieces = _liste(pieces)
    motif = (motif or "").strip()
    if not pieces:
        frappe.throw("Aucune dette choisie.")
    if str(impact) not in ("0", "1"):
        frappe.throw("Dites si cette perte compte ou non dans le profil de paiement du client.")
    if not motif:
        frappe.throw("Le motif est obligatoire : il explique la perte à celui qui relira.")
    impact = int(impact)
    jour, qui = getdate(nowdate()), frappe.session.user
    nom_qui = frappe.utils.get_fullname(qui)
    faites = []
    for nom in pieces:
        note = ("Dette passée en perte de non paiement le %s par %s (%s dans son profil de paiement) : %s"
                % (jour.strftime("%d/%m/%Y"), nom_qui, "compte" if impact else "ne compte pas", motif))
        fait = _changer(nom, client, (MODE_DETTE, COMPTE_DETTE), (MODE_PERTE, COMPTE_PERTE), jour, note)
        sur = fait["sur"][0] if fait["sur"] else (None, None)
        decision = frappe.get_doc({
            "doctype": JOURNAL, "client": client,
            "nom_client": frappe.db.get_value("Customer", client, "customer_name") or client,
            "montant": fait["montant"], "impact_profil": impact, "motif": motif,
            "piece_type": sur[0], "piece": sur[1], "commande": fait["commande"], "ligne_uid": fait["ligne_uid"],
            "dette_origine": fait["ancienne"], "date_dette": fait["date_ancienne"],
            "ecriture_perte": fait["nouvelle"], "date_perte": jour, "decide_par": qui, "decide_le": now_datetime(),
        })
        decision.flags.ignore_permissions = True
        decision.insert()
        fait["decision"] = decision.name
        # La perte est validée et notée : la dette annulée n'a plus de raison de rester.
        fait["suppression"] = _supprimer(fait["ancienne"])
        faites.append(fait)
    _recalculer_badge(client)
    return {"client": client, "faites": faites, "total": flt(sum(f["montant"] for f in faites), 3), "impact": impact}


@frappe.whitelist()
def remettre_en_dette(decision):
    """Défait une décision : la perte redevient une dette, à sa date d'origine."""
    _exiger_direction()
    d = frappe.get_doc(JOURNAL, decision)
    if d.annulee:
        frappe.throw("Cette perte a déjà été remise en dette.")
    if d.get("classement"):
        frappe.throw("Cette perte n'a pas été créée par ce bouton : elle a seulement été classée. "
                     "Rien à remettre en dette.")
    perte = _ecriture_vivante(d)
    if not perte:
        frappe.throw("L'écriture de perte de cette décision est introuvable : à rectifier à la main.")
    jour = getdate(d.date_dette or nowdate())
    note = ("Perte remise en dette le %s par %s" % (getdate(nowdate()).strftime("%d/%m/%Y"),
                                                    frappe.utils.get_fullname(frappe.session.user)))
    fait = _changer(perte, d.client, (MODE_PERTE, COMPTE_PERTE), (MODE_DETTE, COMPTE_DETTE), jour, note)
    d.flags.ignore_permissions = True
    # Le lien vers la perte est retiré AVANT de la supprimer (un lien vivant bloquerait la suppression) ;
    # son numéro reste écrit dans le journal.
    d.db_set({"annulee": 1, "annulee_par": frappe.session.user, "annulee_le": now_datetime(),
              "dette_retablie": fait["nouvelle"], "ecriture_perte": None, "perte_supprimee": perte})
    suppression = _supprimer(perte)
    _recalculer_badge(d.client)
    return {"client": d.client, "dette": fait["nouvelle"], "montant": fait["montant"], "suppression": suppression}


# ── Lecture ──────────────────────────────────────────────────────────────────

def _ecriture_vivante(d) -> str | None:
    """La pièce de perte d'une décision, telle qu'elle existe AUJOURD'HUI : le Server Script peut l'avoir
    recréée sous un autre numéro si l'échéancier a été retouché."""
    if d.get("ecriture_journal"):
        return (d.get("ecriture_journal")
                if frappe.db.get_value("Journal Entry", d.get("ecriture_journal"), "docstatus") == 1 else None)
    if d.get("ecriture_perte") and frappe.db.get_value("Payment Entry", d.get("ecriture_perte"), "docstatus") == 1:
        return d.get("ecriture_perte")
    if d.get("commande") and d.get("ligne_uid"):
        return frappe.db.get_value("Payment Entry", {
            "custom_source_sales_order": d.get("commande"), "custom_source_row_uid": d.get("ligne_uid"),
            "mode_of_payment": MODE_PERTE, "docstatus": 1}, "name")
    return None


def _journal(clients=None) -> list:
    if not frappe.db.table_exists(JOURNAL):
        return []
    filtres = {"annulee": 0}
    if clients is not None:
        if not clients:
            return []
        filtres["client"] = ["in", list(clients)]
    return frappe.get_all(JOURNAL, filters=filtres, limit_page_length=0, order_by="decide_le",
                          fields=["name", "client", "montant", "impact_profil", "motif", "piece_type", "piece",
                                  "commande", "ligne_uid", "ecriture_perte", "ecriture_journal", "classement",
                                  "date_perte", "date_dette", "decide_par", "decide_le"])


def decisions(client=None) -> dict:
    """CONTRAT DE LECTURE POUR LE BADGE DE PAIEMENT.

    {nom de la pièce de perte : {"impact": bool, "montant", "client", "piece", "commande", "date_perte",
    "date_dette", "decision", "type", "classement"}} — les pertes DÉCIDÉES et non défaites : celles du bouton,
    et les pertes plus anciennes que la direction a classées après coup (`classement` vrai).
    `impact` False : la perte ne compte pas dans le profil de paiement (ajustement neutre). `impact` True :
    elle compte — le client n'a pas payé. Une perte absente de ce dictionnaire garde la règle d'avant.

    `type` : « Payment Entry » ou « Journal Entry ». Une perte classée peut être une pièce de paiement dont le
    mode n'est PAS « Perte de paiement » (les pertes de 2024 sont des « Dette non payée » portées au compte de
    perte) ou une écriture de journal : la clé est son nom, quel que soit son type. Une écriture de journal qui
    porte la perte de plusieurs clients additionne ici les montants du client demandé."""
    out = {}
    for d in _journal([client] if client else None):
        nom = _ecriture_vivante(d)
        if not nom:
            continue
        if nom in out and out[nom]["client"] == d.client:
            out[nom]["montant"] = flt(out[nom]["montant"] + flt(d.montant, 3), 3)
            out[nom]["impact"] = out[nom]["impact"] or bool(d.impact_profil)
            continue
        out[nom] = {"impact": bool(d.impact_profil), "montant": flt(d.montant, 3), "client": d.client,
                    "piece": d.piece, "commande": d.commande, "date_perte": d.date_perte,
                    "date_dette": d.date_dette, "decision": d.name,
                    "type": "Journal Entry" if d.ecriture_journal else "Payment Entry",
                    "classement": bool(d.classement)}
    return out


# ── Pertes déjà passées : la direction les classe après coup ──────────────────

def impact_classe(client: str, comptent) -> int:
    """1 si la direction a dit que les pertes de ce client COMPTENT dans son profil, 0 sinon."""
    return 1 if client in set(comptent or ()) else 0


def a_classer(pertes: list, deja: set, jusqu_au=None) -> list:
    """Les pertes qui n'ont pas encore de décision. `deja` : {(type, nom de la pièce, client)}.
    `jusqu_au` : la direction n'a tranché que sur les pertes qu'elle a VUES — une perte passée après ce jour
    attend sa propre décision. Pure."""
    limite = str(jusqu_au)[:10] if jusqu_au else None
    return [p for p in pertes
            if (p.get("type"), p.get("name"), p.get("client")) not in deja and flt(p.get("montant"), 3) > 0
            and not (limite and str(p.get("jour") or "")[:10] > limite)]


def pertes_existantes(client=None) -> list:
    """Toutes les pertes de non paiement des clients, quelle que soit leur origine : pièce de paiement portée au
    compte de perte (bouton, livraison partielle, échéancier, anciennes « Dette non payée » de 2024) et écriture
    de journal qui débite le compte de perte en créditant un client. Lecture seule."""
    filtre_pe = "AND pe.party = %(client)s" if client else ""
    filtre_je = "AND b.party = %(client)s" if client else ""
    args = {"compte": COMPTE_PERTE, "client": client}
    pieces = frappe.db.sql("""
        SELECT 'Payment Entry' AS type, pe.name, pe.posting_date AS jour, pe.party AS client, pe.paid_amount AS montant,
               (SELECT r.reference_doctype FROM `tabPayment Entry Reference` r WHERE r.parent = pe.name ORDER BY r.idx LIMIT 1) AS piece_type,
               (SELECT r.reference_name FROM `tabPayment Entry Reference` r WHERE r.parent = pe.name ORDER BY r.idx LIMIT 1) AS piece
        FROM `tabPayment Entry` pe
        WHERE pe.docstatus = 1 AND pe.payment_type = 'Receive' AND pe.party_type = 'Customer'
          AND pe.paid_to = %(compte)s {0}""".format(filtre_pe), args, as_dict=True)
    ecritures = frappe.db.sql("""
        SELECT 'Journal Entry' AS type, je.name, je.posting_date AS jour, b.party AS client, SUM(b.credit) AS montant,
               MAX(b.reference_type) AS piece_type, MAX(b.reference_name) AS piece
        FROM `tabJournal Entry` je
        JOIN `tabJournal Entry Account` b ON b.parent = je.name
        WHERE je.docstatus = 1 AND b.party_type = 'Customer' AND b.credit > 0 {0}
          AND EXISTS (SELECT 1 FROM `tabJournal Entry Account` a
                      WHERE a.parent = je.name AND a.account = %(compte)s AND a.debit > 0)
        GROUP BY je.name, je.posting_date, b.party""".format(filtre_je), args, as_dict=True)
    return [p for p in list(pieces) + list(ecritures) if p.client]


def classer_existantes(comptent=(), motif="", apercu=False, jusqu_au=None) -> dict:
    """Écrit la décision de la direction sur les pertes DÉJÀ passées et pas encore classées : « compte » pour les
    clients de `comptent`, « ne compte pas » pour tous les autres. Aucune écriture comptable : seulement le journal.
    Rejouable : une perte déjà classée (ou décidée par le bouton) n'est pas touchée. `jusqu_au` : les pertes
    passées après ce jour ne sont pas classées (la direction ne les a pas vues)."""
    deja = set()
    for d in frappe.get_all(JOURNAL, filters={"annulee": 0}, limit_page_length=0,
                            fields=["client", "ecriture_perte", "ecriture_journal"]):
        if d.ecriture_journal:
            deja.add(("Journal Entry", d.ecriture_journal, d.client))
        if d.ecriture_perte:
            deja.add(("Payment Entry", d.ecriture_perte, d.client))
    lignes = a_classer(pertes_existantes(), deja, jusqu_au)
    bilan = {"classees": 0, "comptent": 0, "montant": 0.0, "montant_comptent": 0.0, "clients_comptent": set()}
    for p in lignes:
        impact = impact_classe(p.client, comptent)
        bilan["classees"] += 1
        bilan["montant"] = flt(bilan["montant"] + flt(p.montant, 3), 3)
        if impact:
            bilan["comptent"] += 1
            bilan["montant_comptent"] = flt(bilan["montant_comptent"] + flt(p.montant, 3), 3)
            bilan["clients_comptent"].add(p.client)
        if apercu:
            continue
        piece_type = p.piece_type if p.piece_type in ("Sales Order", "Sales Invoice") and p.piece else None
        doc = frappe.get_doc({
            "doctype": JOURNAL, "client": p.client,
            "nom_client": frappe.db.get_value("Customer", p.client, "customer_name") or p.client,
            "montant": flt(p.montant, 3), "impact_profil": impact, "motif": motif, "classement": 1,
            "piece_type": piece_type, "piece": p.piece if piece_type else None,
            "commande": p.piece if piece_type == "Sales Order" else None,
            "ecriture_perte": p.name if p.type == "Payment Entry" else None,
            "ecriture_journal": p.name if p.type == "Journal Entry" else None,
            "date_perte": p.jour, "decide_par": frappe.session.user, "decide_le": now_datetime(),
        })
        doc.flags.ignore_permissions = True
        doc.insert()
    bilan["clients_comptent"] = sorted(bilan["clients_comptent"])
    return bilan


def lignes_pour_relance() -> dict:
    """{client: [lignes]} au format des impayés passés en perte de `api.get_relance_clients`."""
    out = {}
    for d in _journal():
        if d.classement:
            continue        # perte ancienne classée après coup : elle n'a jamais été une dette de cette page
        out.setdefault(d.client, []).append(frappe._dict(
            name=d.ecriture_perte, restant=flt(d.montant, 3), posting_date=d.date_perte,
            reference_no=d.piece or d.commande or "", je=None, customer=d.client,
            decision=d.name, impact=int(d.impact_profil or 0), motif=d.motif or ""))
    return out


def fiche_relance(client: str) -> dict:
    """Un client qui ne doit plus rien mais dont une dette est passée en perte : la ligne que la page attend."""
    c = frappe.db.get_value("Customer", client, ["customer_name", "customer_group", "custom_liste_telephone", "email_id"],
                            as_dict=True) or {}
    return {"customer": client, "customer_name": c.get("customer_name") or client,
            "customer_group": c.get("customer_group") or "", "telephone": c.get("custom_liste_telephone") or "",
            "email": c.get("email_id") or "", "dettes": 0.0, "cheques": 0.0, "traites": 0.0, "total": 0.0}


@frappe.whitelist()
def pour_fiche(client):
    """Les dettes de ce client passées en perte par la direction, pour sa fiche : on y lit que la somme n'est
    plus due, depuis quand, pourquoi, et si elle compte dans son profil de paiement."""
    if not client or not frappe.has_permission("Customer", "read", client):
        return []
    return [{"montant": flt(d.montant, 3), "date": str(d.date_perte or ""), "piece": d.piece or d.commande or "",
             "impact": int(d.impact_profil or 0), "motif": d.motif or "",
             "par": frappe.utils.get_fullname(d.decide_par) if d.decide_par else ""}
            for d in _journal([client])]


@frappe.whitelist()
def contexte():
    """Pour la page : la direction voit le bouton, les autres non."""
    return {"peut": peut()}
