"""
Backend du Rapport Caisse Journalière (Page custom).

Porte la logique de l'ancien Script Report vers une API whitelisted qui renvoie
du JSON structuré, rendu par une Page Desk (customize_erpnext/page/rapport_caisse_journaliere).
"""

import re

import frappe
from frappe.utils import cint, flt, getdate

from customization_app.caisse_depenses import (
    COMPTE_DECOUVERT, MODE_PAIEMENT_TRAITE, MODE_TRAITE,
    PREFIXE_TRAITE_FOURNISSEUR, TYPE_AVANCE_COMMANDE, banque_du_compte, parser_traites,
)
from customization_app.caisse_depenses import TYPE_REGLEMENT as TYPE_REGLEMENT_FOURNISSEUR
from customization_app.caisse_paiements import MODES_NON_ENCAISSES, a_compter, total_encaisse

COMPANY = "AquaWorld & Servicing"
MODE_CARTE = "Carte de crédit"

# Hors caisse (décision utilisateur 19/08) — exclus par IDENTIFIANTS, jamais par nom
# (Economiq a deux fiches aux orthographes différentes) :
#   - Ayman Tekfa, Nizar Maddouri : hors équipe ;
#   - Catalogue POS : compte TECHNIQUE, pas une personne.
# L'équipe de caisse : Akram, Jamel Aloui, Sadok Bouziri, Mohamed Hedi Chouchane,
# Nejib Koubaa, Wassim Koubaa.
EXCLUS_UTILISATEURS = {
    "aymen.tekfa96@gmail.com",
    "aquaworld.commercial@gmail.com",
    "catalogue.pos@aquaworld.com",
}
EXCLUS_EMPLOYES = {"HR-EMP-00008", "HR-EMP-00009"}

# Le PARTENAIRE Economiq : sa caisse n'est visible que de la direction (décision 19/08).
ECONOMIQ_UTILISATEUR = "economiqaquasolutions23@gmail.com"
ECONOMIQ_EMPLOYE = "HR-EMP-00007"
PEUVENT_VOIR_ECONOMIQ = {
    "koubaawassim@gmail.com",        # Wassim Koubaa
    "jimmyks007@gmail.com",          # Jamel Aloui
    "aquaworld.servicing@gmail.com", # Nejib Koubaa
}


def _exclusions():
    """Exclusions effectives pour l'utilisateur CONNECTÉ : Economiq ne se montre
    qu'à la direction, les comptes techniques/hors équipe jamais."""
    exclus_u = set(EXCLUS_UTILISATEURS)
    exclus_e = set(EXCLUS_EMPLOYES)
    if frappe.session.user not in PEUVENT_VOIR_ECONOMIQ:
        exclus_u.add(ECONOMIQ_UTILISATEUR)
        exclus_e.add(ECONOMIQ_EMPLOYE)
    return exclus_u, exclus_e


def _ma_caisse(employees, users):
    """Le nom affiché de la caisse de l'utilisateur connecté, s'il en a une."""
    moi = frappe.session.user
    for e in employees:
        if (e.user_email or "") == moi:
            return e.employee_name
    for u in users:
        if u.name == moi:
            return u.full_name
    return None

SO_STATUS_FR = {
    "Draft": "Brouillon",
    "To Bill": "À facturer",
    "To Deliver": "À livrer",
    "To Deliver and Bill": "À livrer et facturer",
    "Completed": "Terminé",
    "Closed": "Fermé",
    "Cancelled": "Annulé",
    "On Hold": "En attente",
}


# Les rôles qui donnent une caisse à un compte SANS fiche employé (la direction). Un compte technique — les assistants
# du MCP « Assistant ChatGPT » / « Assistant Articles », créés le 23/11/2026 — n'en a aucun : il n'a pas de caisse.
DOMAINE_TECHNIQUE = "@aquaworld.local"
ROLES_CAISSE = ("Sales User", "Sales Manager", "Accounts User", "Accounts Manager", "System Manager")


def noms_du_selecteur(employees, users, avec_role_caisse, debut=None) -> list:
    """Les caisses proposées par la liste déroulante. PURE.

    Demande du 26/11/2026 (« pourquoi j'ai toute cette liste ? ») : la liste montrait les deux assistants du MCP et les
    employés partis (Akram, Mohamed Hedi).
      · un employé de la société a une caisse ; PARTI, il n'est proposé que si la période affichée commence au plus tard
        le jour de son départ (son historique reste consultable en remontant la date) ;
      · un compte sans fiche employé n'en a une que s'il porte un rôle de caisse (`avec_role_caisse`).
    `employees` : [{employee_name, user_email, status, relieving_date}] ; `users` : [{name, full_name}] ;
    `debut` : le premier jour affiché (None = pas de période : tous les employés, pour les réglages et l'historique)."""
    noms = set()
    for e in employees or []:
        if not e.get("employee_name"):
            continue
        depart = e.get("relieving_date")
        if debut and (e.get("status") or "Active") == "Left" and depart and str(debut)[:10] > str(depart)[:10]:
            continue
        noms.add(e["employee_name"])
    emails_employes = {e.get("user_email") for e in employees or [] if e.get("user_email")}
    for u in users or []:
        # Les comptes techniques (@aquaworld.local : assistants du MCP, agent du CRM) n'ont jamais de caisse, quels que
        # soient leurs rôles.
        if (u.get("name") or "").lower().endswith(DOMAINE_TECHNIQUE):
            continue
        if u.get("full_name") and u.get("name") not in emails_employes and u.get("name") in (avec_role_caisse or ()):
            noms.add(u["full_name"])
    return sorted(noms)


def _avec_role_caisse(users) -> set:
    noms = [u.get("name") for u in users or [] if u.get("name")]
    if not noms:
        return set()
    return set(frappe.get_all("Has Role", filters={"parenttype": "User", "parent": ["in", noms], "role": ["in", ROLES_CAISSE]},
                              pluck="parent"))


def _personnel():
    """Même périmètre pour le rapport, le sélecteur et le résumé de la session."""
    exclus_u, exclus_e = _exclusions()
    employees = [e for e in frappe.db.sql(
        """SELECT e.name AS employee_id, e.employee_name, e.user_id AS user_email, e.status, e.relieving_date,
                  e.custom_sous_traitant, e.custom_ecran_simplifie
           FROM `tabEmployee` e WHERE e.company = %s""", COMPANY, as_dict=True)
        if e.employee_id not in exclus_e and (e.user_email or "") not in exclus_u]
    users = [u for u in frappe.get_all(
        "User", filters={"enabled": 1, "user_type": "System User", "name": ["not in", ["Administrator", "Guest"]]},
        fields=["name", "full_name"]) if u.name not in exclus_u]
    return employees, users


def noms_caisses():
    """Les noms de caisse acceptés (réglages, argent liquide, caisse payeuse) : employés de la société (nom d'employé,
    partis compris : leur historique existe) + comptes sans fiche employé qui ont un rôle de caisse, exclusions comprises."""
    employees, users = _personnel()
    return noms_du_selecteur(employees, users, _avec_role_caisse(users))


def _unbilled_sos(user, start_date, end_date):
    # Une fiche Employé sans compte n'a créé aucune commande : sans ce garde-fou, la requête sans filtre sur l'auteur lui
    # donnait les commandes magasin de TOUS les vendeurs parcourus après elle (audit n° 76, 16/12/2026).
    if not user:
        return []
    conds = ["so.transaction_date BETWEEN %s AND %s", "so.owner = %s"]
    vals = [start_date, end_date, user]
    conds.append(
        "NOT EXISTS (SELECT 1 FROM `tabTache de travail` tt "
        "WHERE tt.commande_client = so.name AND tt.docstatus < 2)"
    )
    where = " AND ".join(conds)
    return frappe.db.sql(
        f"""SELECT DISTINCT so.name, so.customer, so.transaction_date, so.grand_total, so.owner
            FROM `tabSales Order` so WHERE {where} ORDER BY so.transaction_date DESC""",
        tuple(vals), as_dict=True,
    )


def _taches(staff, start_date, end_date):
    conds = []
    vals = []
    if staff:
        conds.append("tt.custom_choix_du_staff = %s")
        vals.append(staff)
    conds.append("tt.starts_on BETWEEN %s AND %s")
    vals.extend([f"{start_date} 00:00:00", f"{end_date} 23:59:59"])
    where = " AND ".join(conds) if conds else "1=1"
    return frappe.db.sql(
        f"""SELECT DISTINCT tt.name, tt.custom_type_dintervention, tt.custom_employé,
                   tt.custom_client, tt.commande_client, tt.status, tt.starts_on
            FROM `tabTache de travail` tt WHERE {where} ORDER BY tt.starts_on DESC""",
        tuple(vals), as_dict=True,
    )


def _links(sales_order):
    sis = frappe.db.sql(
        """SELECT DISTINCT si.name, si.grand_total, si.docstatus FROM `tabSales Invoice` si
           INNER JOIN `tabSales Invoice Item` sii ON sii.parent = si.name
           WHERE sii.sales_order = %s AND si.docstatus < 2""",
        (sales_order,), as_dict=True,
    )
    si_names = [r.name for r in sis]

    dns = frappe.db.sql(
        """SELECT DISTINCT dn.name, dn.grand_total, dn.docstatus FROM `tabDelivery Note` dn
           INNER JOIN `tabDelivery Note Item` dni ON dni.parent = dn.name
           WHERE dni.against_sales_order = %s AND dn.docstatus < 2""",
        (sales_order,), as_dict=True,
    )

    pes = []
    if si_names:
        ph = ",".join(["%s"] * len(si_names))
        inv_pes = frappe.db.sql(
            f"""SELECT DISTINCT pe.name, pe.posting_date, DATE(pe.creation) AS creation_date,
                pe.paid_amount, pe.mode_of_payment, pe.reference_no, pe.owner
                FROM `tabPayment Entry` pe
                INNER JOIN `tabPayment Entry Reference` per ON per.parent = pe.name
                WHERE per.reference_doctype = 'Sales Invoice' AND per.reference_name IN ({ph})
                  AND pe.docstatus = 1 AND pe.payment_type = 'Receive' AND IFNULL(pe.custom_exclu_caisse, 0) = 0""",
            tuple(si_names), as_dict=True,
        )
        for pe in inv_pes:
            pe["link_type"] = "Invoice"
            pes.append(pe)
        direct = frappe.db.sql(
            f"""SELECT DISTINCT pe.name, pe.posting_date, DATE(pe.creation) AS creation_date,
                pe.paid_amount, pe.mode_of_payment, pe.reference_no, pe.owner
                FROM `tabPayment Entry` pe
                INNER JOIN `tabPayment Entry Reference` per ON per.parent = pe.name
                WHERE per.reference_doctype = 'Sales Order' AND per.reference_name = %s
                  AND pe.docstatus = 1 AND pe.payment_type = 'Receive' AND IFNULL(pe.custom_exclu_caisse, 0) = 0
                  AND pe.name NOT IN (
                      SELECT DISTINCT per2.parent FROM `tabPayment Entry Reference` per2
                      WHERE per2.reference_doctype = 'Sales Invoice' AND per2.reference_name IN ({ph}))""",
            (sales_order,) + tuple(si_names), as_dict=True,
        )
    else:
        direct = frappe.db.sql(
            """SELECT DISTINCT pe.name, pe.posting_date, DATE(pe.creation) AS creation_date,
                pe.paid_amount, pe.mode_of_payment, pe.reference_no, pe.owner
               FROM `tabPayment Entry` pe
               INNER JOIN `tabPayment Entry Reference` per ON per.parent = pe.name
               WHERE per.reference_doctype = 'Sales Order' AND per.reference_name = %s
                 AND pe.docstatus = 1 AND pe.payment_type = 'Receive' AND IFNULL(pe.custom_exclu_caisse, 0) = 0""",
            (sales_order,), as_dict=True,
        )
    for pe in direct:
        pe["link_type"] = "Direct SO"
        pes.append(pe)

    return sis, dns, pes


def _repartitions(noms):
    """{paiement: {"lignes": [...], "non_affecte": x}} : sur quelles pièces chaque paiement est ventilé
    (`Payment Entry Reference.allocated_amount`), dans l'ordre de saisie. Une ligne sur une facture porte aussi les
    commandes que la facture règle ; une ligne sur une commande, la commande elle-même."""
    noms = sorted({n for n in noms or [] if n})
    if not noms:
        return {}
    refs = frappe.db.sql(
        """SELECT per.parent, per.reference_doctype, per.reference_name, per.allocated_amount,
                  so.transaction_date AS so_date, si.posting_date AS si_date
           FROM `tabPayment Entry Reference` per
           LEFT JOIN `tabSales Order` so ON per.reference_doctype = 'Sales Order' AND so.name = per.reference_name
           LEFT JOIN `tabSales Invoice` si ON per.reference_doctype = 'Sales Invoice' AND si.name = per.reference_name
           WHERE per.parent IN %s ORDER BY per.parent, per.idx""", (tuple(noms),), as_dict=True)
    factures = sorted({r.reference_name for r in refs if r.reference_doctype == "Sales Invoice"})
    commandes_de = {}
    if factures:
        for r in frappe.db.sql(
                """SELECT DISTINCT parent, sales_order FROM `tabSales Invoice Item`
                   WHERE parent IN %s AND IFNULL(sales_order, '') != ''""", (tuple(factures),), as_dict=True):
            commandes_de.setdefault(r.parent, set()).add(r.sales_order)
    out = {r.name: {"lignes": [], "non_affecte": flt(r.unallocated_amount, 3)} for r in frappe.db.sql(
        "SELECT name, unallocated_amount FROM `tabPayment Entry` WHERE name IN %s", (tuple(noms),), as_dict=True)}
    for r in refs:
        if r.reference_doctype == "Sales Order":
            commandes = [r.reference_name]
        elif r.reference_doctype == "Sales Invoice":
            commandes = sorted(commandes_de.get(r.reference_name) or ())
        else:
            commandes = []
        out.setdefault(r.parent, {"lignes": [], "non_affecte": 0.0})["lignes"].append({
            "doctype": r.reference_doctype, "name": r.reference_name, "date": str(r.so_date or r.si_date or ""),
            "montant": flt(r.allocated_amount, 3), "commandes": commandes,
        })
    return out


def part_de_la_commande(repartition, sales_order, montant_piece) -> float:
    """Ce qu'un paiement règle de `sales_order` : ses lignes sur la commande ou sur une facture de la commande. Sans
    ventilation lisible, le montant de la pièce. Une facture qui regroupe plusieurs commandes donne sa ligne entière à
    chacune (aucune ventilation plus fine n'existe). Fonction pure."""
    lignes = (repartition or {}).get("lignes") or []
    part = sum(flt(l.get("montant")) for l in lignes if sales_order in (l.get("commandes") or ()))
    return flt(part if lignes and part else montant_piece, 3)


def _dans_periode(valeur, d1, d2):
    return bool(valeur) and getdate(d1) <= getdate(valeur) <= getdate(d2)


# Ni la dette ni la perte de non paiement ne sont des AVANCES (décision utilisateur 06/10/2026) :
# l'avance, c'est de l'argent reçu avant la journée — tous les autres modes. Une dette (ou une perte)
# saisie avant reste celle de la journée de l'intervention : elle reste visible hors total encaissé.
MODES_PAS_AVANCE = MODES_NON_ENCAISSES


def _hors_periode(p, d1, d2):
    """VRAIE avance antérieure : ni la date comptable ni la date de SAISIE ne
    tombent dans la période — exclue des totaux du jour. Un paiement saisi
    aujourd'hui mais antidaté (mauvaise date entrée par l'employé) COMPTE :
    l'argent est entré aujourd'hui (même règle que les anciennes commandes).
    Une dette ou une perte n'est jamais une avance (MODES_PAS_AVANCE)."""
    if not (d1 and d2):
        return False
    if (p.get("mode_of_payment") or p.get("mode")) in MODES_PAS_AVANCE:
        return False
    return not (_dans_periode(p.get("posting_date"), d1, d2)
                or _dans_periode(p.get("creation_date"), d1, d2))


def _antidate(p, d1, d2):
    """Saisi dans la période mais daté hors : compté, signalé ⚠."""
    if not (d1 and d2):
        return False
    return (_dans_periode(p.get("creation_date"), d1, d2)
            and not _dans_periode(p.get("posting_date"), d1, d2))


def _build_order(so_name, task, so_meta, d1=None, d2=None):
    """Assemble un dict commande prêt pour le front. `d1`/`d2` bornent la CAISSE :
    un paiement daté hors période (l'AVANCE d'une commande finalisée aujourd'hui)
    reste visible dans le détail mais est marqué `hors_periode` — il ne doit
    jamais entrer dans les totaux du jour."""
    sis, dns, pes = _links(so_name)
    # Un paiement peut régler plusieurs commandes (« Encaisser une dette » : un chèque pour la commande du jour et une
    # ancienne, FM WATER PLUS 16/12/2026) : la commande ne compte que SA part ; la pièce garde son montant (`amount`).
    repartition = _repartitions([p.get("name") for p in pes])
    for p in pes:
        p["part"] = part_de_la_commande(repartition.get(p.get("name")), so_name, p.get("paid_amount"))

    ptt = so_meta.get("payment_terms_template")
    is_aramex = (ptt == "Livraison Aramex")
    has_dette = any((p.get("mode_of_payment") == "Dette non payée") for p in pes)

    intervention = task.get("custom_type_dintervention") if task else None
    if is_aramex and has_dette:
        intervention = "Livraison Aramex"

    total_affecte = flt(sum(flt(p.get("part")) for p in pes), 3)
    gt = flt(so_meta.get("grand_total"))
    if total_affecte < gt - 0.5:
        alert = "underpaid"
    elif total_affecte > gt + 0.5:
        alert = "overpaid"
    elif not sis:
        alert = "unbilled"
    else:
        alert = None

    tache_status = task.get("status") if task else None
    task_open = (tache_status == "Open")

    # Avertissements de cohérence
    is_validated = (so_meta.get("docstatus") == 1)
    warnings = []
    if is_validated:
        draft_invoices = [s.name for s in sis if s.docstatus == 0]
        draft_bls = [d.name for d in dns if d.docstatus == 0]
        inv_valid = sum(flt(s.grand_total) for s in sis if s.docstatus == 1)
        dn_valid = sum(flt(d.grand_total) for d in dns if d.docstatus == 1)
        has_valid_invoice = inv_valid > 0.5

        # 1) Contrôle des paiements : basé sur la facture si elle existe (validée), sinon sur la commande.
        if has_valid_invoice:
            if abs(total_affecte - inv_valid) > 0.5:
                warnings.append({
                    "type": "payment",
                    "message": "Total affecté (dettes et pertes incluses) (%.3f) ≠ Total des factures TTC (%.3f)" % (total_affecte, inv_valid),
                })
        else:
            if abs(total_affecte - gt) > 0.5:
                warnings.append({
                    "type": "payment",
                    "message": "Total affecté (dettes et pertes incluses) (%.3f) ≠ Total TTC de la commande (%.3f)" % (total_affecte, gt),
                })

        # 2) Facture(s) liée(s) mais non validée(s) (brouillon)
        if draft_invoices:
            warnings.append({
                "type": "invoice_draft",
                "message": "Facture(s) non validée(s) : " + ", ".join(draft_invoices),
            })

        # 3) Bon(s) de livraison non validé(s) (brouillon)
        if draft_bls:
            warnings.append({
                "type": "delivery_draft",
                "message": "Bon(s) de livraison non validé(s) : " + ", ".join(draft_bls),
            })

        # 4) Total des BL validés ≠ Total des factures TTC
        if has_valid_invoice and dn_valid > 0.5 and abs(dn_valid - inv_valid) > 0.5:
            warnings.append({
                "type": "delivery",
                "message": "Total des BL validés (%.3f) ≠ Total des factures TTC (%.3f)" % (dn_valid, inv_valid),
            })

        # 5) Paiement en « Dette non payée » hors Livraison Aramex
        if has_dette and not is_aramex:
            warnings.append({
                "type": "dette",
                "message": "Commande validée avec paiement en « Dette non payée » (hors Livraison Aramex)",
            })

    # 6) Tâche de travail ouverte (indépendant de la validation)
    if task_open:
        warnings.append({
            "type": "task_open",
            "message": "Tâche de travail ouverte : à fermer, ou à déplacer si le client souhaite un autre rendez-vous.",
        })

    return {
        "sales_order": so_name,
        "jour_activite": str((task or {}).get("starts_on") or so_meta.get("transaction_date") or "")[:10],
        "customer": so_meta.get("customer"),
        "date": str(so_meta.get("transaction_date") or ""),
        "grand_total": gt,
        "status": SO_STATUS_FR.get(so_meta.get("status"), so_meta.get("status")),
        "status_raw": so_meta.get("status"),
        "intervention": intervention,
        "tache_reference": task.get("name") if task else None,
        "tache_employee": task.get("custom_employé") if task else None,
        "tache_status": tache_status,
        "task_open": task_open,
        # La cohérence des affectations inclut la dette et la perte. Le libellé « payé » les exclut.
        "total_paid": flt(sum(flt(p["part"]) for p in pes if p.get("mode_of_payment") not in MODES_NON_ENCAISSES), 3),
        "total_affecte": total_affecte,
        "alert": alert,
        "is_validated": is_validated,
        "warnings": warnings,
        "payments": [
            {
                "name": p.get("name"),
                "date": str(p.get("posting_date") or ""),
                "mode": p.get("mode_of_payment") or "",
                # La PIÈCE reçue (ce qui se compte) ; `part` : ce qu'elle règle de cette commande ; `repartition` :
                # toutes ses lignes (commandes, factures) quand elle en règle plusieurs.
                "amount": flt(p.get("paid_amount")),
                "part": flt(p.get("part"), 3),
                "repartition": (repartition.get(p.get("name")) or {}).get("lignes") or [],
                "non_affecte": flt((repartition.get(p.get("name")) or {}).get("non_affecte"), 3),
                # L'auteur affiché peut être différent du technicien ou du détenteur au comptage.
                "auteur": frappe.utils.get_fullname(p.get("owner")) if p.get("owner") else "",
                "reference_no": p.get("reference_no") or "",
                "link_type": p.get("link_type"),
                "creation_date": str(p.get("creation_date") or ""),
                "hors_periode": _hors_periode(p, d1, d2),
                "antidate": _antidate(p, d1, d2),
            }
            for p in pes
        ],
        "is_aramex": is_aramex,
        "delivery_notes": [{"name": d.name, "grand_total": flt(d.grand_total),
                            "docstatus": d.docstatus} for d in dns],
        "sales_invoices": [{"name": s.name, "grand_total": flt(s.grand_total)} for s in sis],
    }


# Comptes de caisse surveillés pour les paiements « hors périmètre »
# (règlements d'anciennes commandes saisis pendant la période de vérification).
# « Chèques - % » exclut volontairement « Chèques sans provision - … » (impayés).
CAISSE_ACCOUNTS_LIKE = ("Espèces%", "Chèques - %", "Traite Bancaire%")


#: Un paiement est « né de la validation » s'il a été créé à moins de ce délai de la validation de sa commande.
DELAI_VALIDATION_S = 120


def caisse_du_paiement(auteur, technicien) -> str:
    """Dans quelle caisse compte un paiement encaissé hors des commandes du jour. Fonction pure.
    `auteur` : le nom de celui qui a saisi le paiement ; `technicien` : {caisse, tache} quand le paiement est né de la
    validation, par un compte SANS caisse, d'une commande liée à une tâche — None sinon.
    Règle générale : l'argent est chez celui qui a saisi le paiement (une dette réglée au magasin, une avance prise à
    la commande pour une intervention à venir). Exception (27/11/2026) : la commande validée par le système — le
    bouton « ✅ Valider » de la fenêtre de clôture d'une tâche valide sous « Administrator », qui n'est la caisse de
    personne. L'argent a été encaissé chez le client par le technicien de la tâche : il va dans SA caisse."""
    return (technicien or {}).get("caisse") or auteur


def ne_de_la_validation(cree_le, valide_le, delai=DELAI_VALIDATION_S) -> bool:
    """Le paiement a-t-il été créé au moment où sa commande a été validée ? Fonction pure (deux datetimes)."""
    if not cree_le or not valide_le:
        return False
    return abs((cree_le - valide_le).total_seconds()) < delai


def _numero_ticket(reference):
    """Les dettes portent « Ticket TPE … », les ventes ajoutent un tiret même sans banque."""
    ref = (reference or "").strip()
    if ref.startswith("Ticket TPE "):
        return ref.removeprefix("Ticket TPE ").split(" - ", 1)[0].strip()
    return re.sub(r"^(\d{6})-$", r"\1", ref)


def _cartes_saisies(d1, d2, employees, users, roles, garder):
    """Un ticket par encaissement, même sans vente dans la période, hors du circuit des remises.

    La date de la visite peut décaler la commande au lendemain (08594). Lire directement la pièce,
    sans jointure aux factures ni aux commandes, couvre aussi les dettes et les paiements ventilés.
    """
    from customization_app.avoir_client import COMPTES_PARTENAIRE
    from customization_app.caisse_garde import caisses_des_auteurs

    bureau = {e.employee_id: e.employee_name for e in employees
              if not e.custom_sous_traitant and not e.custom_ecran_simplifie}
    fiches = [frappe._dict(name=e.employee_id, user_id=e.user_email, status=e.status) for e in employees]
    auteurs = caisses_des_auteurs(fiches, bureau, users, roles)
    if garder:
        auteurs = {u: nom for u, nom in auteurs.items() if garder(nom)}
    if not auteurs:
        return None

    paiements = frappe.get_all(
        "Payment Entry",
        filters={"company": COMPANY, "docstatus": 1, "payment_type": "Receive", "party_type": "Customer",
                 "mode_of_payment": MODE_CARTE, "owner": ["in", list(auteurs)],
                 "creation": ["between", [getdate(d1), getdate(d2)]]},
        fields=["name", "owner", "creation", "party", "party_name", "reference_no",
                "paid_amount", "paid_to", "custom_exclu_caisse"],
        order_by="creation, name")
    # Même règle que _links pour les anciennes pièces dont le drapeau d’exclusion est NULL.
    return [{"name": p.name, "caisse": auteurs[p.owner], "date": str(p.creation)[:10],
             "client": p.party_name or p.party or "", "ticket": _numero_ticket(p.reference_no),
             "montant": flt(p.paid_amount, 3)}
            for p in paiements if p.owner in auteurs and not cint(p.custom_exclu_caisse)
            and p.paid_to not in COMPTES_PARTENAIRE]


def _paiements_anciennes_commandes(d1, d2, exclude_names):
    """Payment Entries validés encaissés sur un compte de caisse pendant la
    période (date comptable OU date de création — attrape les saisies
    antidatées), et qui n'appartiennent à aucune commande du rapport :
    ce sont des règlements d'anciennes commandes à tracer dans la caisse.
    Un paiement RÉÉMIS (ACC-PAY-…-1, créé par l'annulation d'une facture qui
    réémet ses paiements) n'est pas une saisie antidatée : l'argent est entré
    avec l'original — c'est la date de création de l'original qui compte
    (SCPS.Tn, 61,301 DT du 03/08 réapparu dans la caisse du 08/10/2026)."""
    like_conds = " OR ".join(["pe.paid_to LIKE %s"] * len(CAISSE_ACCOUNTS_LIKE))
    vals = [d1, d2, "%s 00:00:00" % d1, d1, d2, d1, d2, *CAISSE_ACCOUNTS_LIKE]
    exclude_sql = ""
    if exclude_names:
        exclude_sql = "AND pe.name NOT IN ({})".format(",".join(["%s"] * len(exclude_names)))
        vals += list(exclude_names)

    pes = frappe.db.sql(
        f"""SELECT pe.name, pe.posting_date,
                   DATE(COALESCE(racine.creation, pe.creation)) AS creation_date,
                   pe.owner, COALESCE(origine.party, pe.party) AS party,
                   COALESCE(origine.party_name, pe.party_name) AS party_name,
                   pe.mode_of_payment, origine.name AS origine_impaye,
                   pe.paid_to, pe.paid_amount, pe.reference_no,
                   IFNULL(pe.custom_exclu_caisse, 0) AS exclu
            FROM `tabPayment Entry` pe
            LEFT JOIN `tabPayment Entry` origine
              ON pe.payment_type = 'Internal Transfer'
             AND pe.paid_from = 'Chèques sans provision - A&S'
             AND (origine.name = pe.custom_impaye_origine
                  OR (pe.paid_to = 'Espèces - A&S' AND origine.name = pe.reference_no))
             AND origine.docstatus = 1
             AND origine.party_type = 'Customer'
            LEFT JOIN `tabPayment Entry` racine
              ON pe.amended_from IS NOT NULL
             AND racine.name = SUBSTRING_INDEX(pe.name, '-', 4)
            WHERE pe.docstatus = 1
              AND (pe.payment_type = 'Receive' OR origine.name IS NOT NULL)
              -- Filtre que les index peuvent servir (25/11/2026 : 0,7 s par appel sans lui, toute la table parcourue
              -- avec une jointure calculée) — impliqué par le suivant : la création d'un paiement réémis suit celle
              -- de son original, donc « création de la racine ≥ d1 » donne « création ≥ d1 ».
              AND (pe.posting_date BETWEEN %s AND %s OR pe.creation >= %s)
              AND (pe.posting_date BETWEEN %s AND %s
                   OR DATE(COALESCE(racine.creation, pe.creation)) BETWEEN %s AND %s)
              AND ({like_conds})
              {exclude_sql}
            ORDER BY pe.posting_date, pe.name""",
        tuple(vals), as_dict=True,
    )
    if not pes:
        return {"paiements": [], "par_mode": {}, "total": 0.0}

    # pièces référencées (commandes / factures) avec leur date d'origine
    names = [p.name for p in pes]
    ph = ",".join(["%s"] * len(names))
    refs = frappe.db.sql(
        f"""SELECT per.parent, per.reference_doctype, per.reference_name, per.allocated_amount,
                   so.transaction_date AS so_date, si.posting_date AS si_date
            FROM `tabPayment Entry Reference` per
            LEFT JOIN `tabSales Order` so
                   ON per.reference_doctype = 'Sales Order' AND so.name = per.reference_name
            LEFT JOIN `tabSales Invoice` si
                   ON per.reference_doctype = 'Sales Invoice' AND si.name = per.reference_name
            WHERE per.parent IN ({ph})""",
        tuple(names), as_dict=True,
    )
    refs_by_pe = {}
    for r in refs:
        refs_by_pe.setdefault(r.parent, []).append({
            "doctype": r.reference_doctype,
            "name": r.reference_name,
            "date": str(r.so_date or r.si_date or ""),
            "montant": flt(r.allocated_amount, 3),
        })

    # qui a saisi le paiement (nom lisible)
    owners = {p.owner for p in pes}
    owner_names = {u.name: u.full_name for u in frappe.get_all(
        "User", filters={"name": ("in", list(owners))}, fields=["name", "full_name"])}
    paiements, par_mode = [], {}
    for p in pes:
        # Une CORRECTION DE SAISIE exclue par l'utilisateur reste visible (et
        # réintégrable) mais ne pèse dans aucun total.
        if not p.exclu:
            par_mode[p.mode_of_payment or "—"] = flt(par_mode.get(p.mode_of_payment or "—", 0)) \
                + flt(p.paid_amount)
        paiements.append({
            "exclu": bool(p.exclu),
            "name": p.name,
            "date": str(p.posting_date or ""),
            "creation_date": str(p.creation_date or ""),
            "antidate": bool(p.posting_date and p.creation_date
                             and str(p.posting_date) != str(p.creation_date)),
            "saisi_par": owner_names.get(p.owner) or p.owner,
            # L'attribution commune aux deux chemins peut ensuite changer la caisse.
            "saisi_par_reel": owner_names.get(p.owner) or p.owner,
            "customer": p.party,
            "customer_name": p.party_name or p.party,
            "mode": p.mode_of_payment or "",
            "compte": p.paid_to,
            "amount": flt(p.paid_amount),
            "reference_no": p.reference_no or "",
            "pieces": refs_by_pe.get(p.name, []) + (
                [{"doctype": "Payment Entry", "name": p.origine_impaye, "date": ""}]
                if p.origine_impaye else []),
        })
    return {
        "paiements": paiements,
        "par_mode": {m: flt(v) for m, v in par_mode.items()},
        "total": total_encaisse(par_mode),
    }


def _mode_depense(compte_credit, remarque, credit):
    """Le mode d'une ligne de crédit d'une écriture de caisse, ou "" si la ligne n'est pas
    un règlement (part « pas payé » sur le découvert). Fonction pure."""
    remarque = remarque or ""
    if compte_credit == "Espèces - A&S":
        return "Espèces"
    if compte_credit == COMPTE_DECOUVERT:
        for t in parser_traites(remarque):
            if abs(round(float(t["montant"] or 0), 3) - round(float(credit or 0), 3)) <= 0.001:
                return "Traite bancaire"
        return ""
    if "Chq N°" in remarque:
        return "Chèque"
    if "virement" in remarque.lower():
        return "Virement"
    return "Carte de crédit"


def _payeur_de_remarque(remarque):
    from customization_app.caisse_depenses import payeur_de_remarque
    return payeur_de_remarque(remarque)


def _depenses_caisse(d1, d2, noms_par_user):
    """Les dépenses saisies en caisse (écritures « Dépense caisse — … ») sur la
    période, attribuées à leur AUTEUR. Le mode se lit sur l'écriture elle-même
    (`_mode_depense`) : crédit Espèces -> Espèces ; crédit découvert -> Traite
    bancaire (seulement si la remarque porte « Traite N° … » du même montant, sinon
    c'est une part « pas payé » qui ne sort de rien) ; « Chq N° » -> Chèque ;
    « virement » -> Virement ; sinon carte."""
    from customization_app.avance_salaire import accordee_par
    # UNE LIGNE PAR CRÉDIT de l'écriture — un paiement fractionné (espèces +
    # chèque) doit compter sa part espèces dans le solde théorique, pas le TTC.
    # Le découvert entre dans la lecture pour les TRAITES (16/09/2026) : la ligne
    # est ensuite retenue seulement si elle correspond à une traite.
    rows = frappe.db.sql(
        """SELECT je.name, je.posting_date, je.owner, je.cheque_no, je.user_remark, je.pay_to_recd_from,
                  je.mode_of_payment, jea.account AS compte_credit,
                  jea.credit_in_account_currency AS credit
           FROM `tabJournal Entry` je
           INNER JOIN `tabJournal Entry Account` jea
                   ON jea.parent = je.name AND jea.credit_in_account_currency > 0
           WHERE je.docstatus = 1 AND je.posting_date BETWEEN %s AND %s
             AND (je.cheque_no LIKE 'Dépense caisse —%%'
                  OR (je.mode_of_payment = %s AND jea.account = %s AND je.user_remark LIKE %s))
           ORDER BY je.posting_date DESC, je.creation DESC, jea.idx""",
        (d1, d2, MODE_PAIEMENT_TRAITE, COMPTE_DECOUVERT, PREFIXE_TRAITE_FOURNISSEUR + "%"), as_dict=True)
    # Deux traites de même montant peuvent sortir de banques différentes. Consommer
    # chaque mention une fois, dans l'ordre des crédits, avant la part « pas payé ».
    traites = {}
    paiements = []
    lignes = []
    nb_credits = {}
    for r in rows:
        remarque = r.user_remark or ""
        banque = ""
        if r.compte_credit == COMPTE_DECOUVERT or (
                r.mode_of_payment == MODE_PAIEMENT_TRAITE and banque_du_compte(r.compte_credit)):
            if r.name not in traites:
                traites[r.name] = parser_traites(remarque, banque_emission=True)
            restantes = traites[r.name]
            traite = next((t for t in restantes if t["montant"] == flt(r.credit, 3)), None)
            if traite:
                restantes.remove(traite)
                banque = traite["banque"]
            elif r.compte_credit == COMPTE_DECOUVERT:
                continue
        paiements.append((r, banque))
        nb_credits[r.name] = nb_credits.get(r.name, 0) + 1
    for r, banque in paiements:
        remark = r.user_remark or ""
        mode = MODE_TRAITE if banque else _mode_depense(r.compte_credit, remark, r.credit)
        m = re.search(r"Type : (.+)", remark)
        description = (r.cheque_no or "").replace("Dépense caisse — ", "")
        traite_fournisseur = remark.startswith(PREFIXE_TRAITE_FOURNISSEUR)
        if traite_fournisseur:
            description = " — ".join(filter(None, (r.pay_to_recd_from, remark.splitlines()[0])))
        if nb_credits.get(r.name, 1) > 1:
            description += " (part %s)" % mode.lower()
        if banque:
            description += " — " + banque
        # Avance sur salaire : l'écriture naît quand l'employé confirme ; c'est celui qui l'a accordée qui l'a donnée.
        saisi_par = accordee_par(remark) or noms_par_user.get(r.owner, r.owner)
        # « Payée de la caisse de : … » (24/11/2026) : la dépense compte dans la caisse du PAYEUR.
        payeur = _payeur_de_remarque(remark)
        lignes.append({
            "name": r.name,
            "doctype": "Journal Entry",
            "date": str(r.posting_date),
            "saisi_par": saisi_par,
            "caisse": payeur or saisi_par,
            "payee_par_collegue": bool(payeur and payeur != saisi_par),
            "type": TYPE_REGLEMENT_FOURNISSEUR if traite_fournisseur else (m.group(1).strip() if m else ""),
            "description": description,
            "mode": mode,
            "banque": banque,
            "montant": flt(r.credit, 3),
        })

    # ⚠️ ET LES PAIEMENTS QUI ONT REMPLACÉ UNE ÉCRITURE DE CAISSE. Quand le
    # comptable valide une facture d'achat capturée en caisse, l'écriture
    # « Dépense caisse — … » est détruite au profit d'un Payment Entry qui porte
    # la référence de la facture (cf. `caisse_depenses`). Sans cette seconde
    # lecture, la dépense DISPARAISSAIT du rapport du jour où elle a été payée,
    # et le solde théorique remontait de son montant. On ne prend que les
    # paiements NÉS DE LA CAISSE — ceux qu'une fiche « Facture Achat a Saisir »
    # désigne — jamais les règlements fournisseurs saisis ailleurs, qui
    # réécriraient des années d'historique.
    paiements = frappe.db.sql(
        """SELECT pe.name, pe.posting_date, pe.owner, pe.paid_amount, pe.paid_from,
                  pe.mode_of_payment, pe.remarks, pe.reference_no, pe.party,
                  f.description AS fiche_description, MAX(f.caisse_payeur) AS caisse_payeur,
                  MAX(f.saisi_par) AS fiche_saisi_par
           FROM `tabPayment Entry` pe
           INNER JOIN `tabFacture Achat a Saisir` f
                   ON f.payment_entry = pe.name
                   OR (f.payment_entries IS NOT NULL
                       AND f.payment_entries LIKE CONCAT('%%"', pe.name, '"%%'))
           WHERE pe.docstatus = 1 AND pe.payment_type = 'Pay'
             AND pe.posting_date BETWEEN %s AND %s
           GROUP BY pe.name
           ORDER BY pe.posting_date DESC, pe.creation DESC""",
        (d1, d2), as_dict=True)
    for r in paiements:
        if r.paid_from == "Espèces - A&S":
            mode = "Espèces"
        elif (r.mode_of_payment or "") in ("Chèque", "Carte de crédit"):
            mode = r.mode_of_payment
        else:
            mode = r.mode_of_payment or "Virement"
        # La caisse de CELUI QUI A SAISI la fiche, pas de celui qui a validé la facture (26/11/2026 : la facture SCPS
        # payée par chèque par Sadok passait dans la caisse du comptable à la validation — 4 paiements sur 17 en prod).
        auteur = r.fiche_saisi_par or r.owner
        saisi_par = noms_par_user.get(auteur, auteur)
        lignes.append({
            "name": r.name,
            "doctype": "Payment Entry",
            "date": str(r.posting_date),
            "saisi_par": saisi_par,
            "caisse": r.caisse_payeur or saisi_par,
            "payee_par_collegue": bool(r.caisse_payeur and r.caisse_payeur != saisi_par),
            "type": "Facture d'achat",
            "description": (r.fiche_description or r.remarks or r.reference_no
                            or r.party or ""),
            "mode": mode,
            "montant": flt(r.paid_amount, 3),
        })
    # ⚠️ ET LES RÈGLEMENTS DE FACTURES FOURNISSEURS FAITS DEPUIS LA CAISSE
    # (« 💸 Factures à payer » -> « Payer », cf. `caisse_depenses.payer_factures`).
    # Ils ne naissent d'aucune fiche de caisse : c'est le drapeau
    # `custom_reglement_caisse` posé à la création qui les désigne — jamais les
    # règlements saisis ailleurs. Leur part ESPÈCES sort du tiroir et doit peser
    # sur le solde théorique de la clôture.
    #
    # ⚠️ La colonne naît d'un patch (`ensure_reglement_caisse_field`) : entre le
    # déploiement du code et le `bench migrate`, elle n'existe pas encore et la
    # requête ferait tomber TOUT le rapport de caisse. On regarde avant de lire.
    deja = {l["name"] for l in lignes}
    reglements = []
    if frappe.db.has_column("Payment Entry", "custom_reglement_caisse"):
        reglements = frappe.db.sql(
            """SELECT pe.name, pe.posting_date, pe.owner, pe.paid_amount, pe.paid_from,
                      pe.mode_of_payment, pe.remarks, pe.reference_no, pe.party
               FROM `tabPayment Entry` pe
               WHERE pe.docstatus = 1 AND pe.payment_type = 'Pay'
                 AND IFNULL(pe.custom_reglement_caisse, 0) = 1
                 AND pe.posting_date BETWEEN %s AND %s
               ORDER BY pe.posting_date DESC, pe.creation DESC""",
            (d1, d2), as_dict=True)
    for r in reglements:
        if r.name in deja:
            continue
        if r.paid_from == "Espèces - A&S":
            mode = "Espèces"
        else:
            mode = r.mode_of_payment or "Virement"
        lignes.append({
            "name": r.name,
            "doctype": "Payment Entry",
            "date": str(r.posting_date),
            "saisi_par": noms_par_user.get(r.owner, r.owner),
            "type": TYPE_REGLEMENT_FOURNISSEUR,
            "description": (r.party or "") + (
                " — %s" % r.reference_no if r.reference_no else ""),
            "mode": mode,
            "montant": flt(r.paid_amount, 3),
        })

    # ⚠️ ET LES PAIEMENTS FAITS SUR UNE COMMANDE D'ACHAT (ticket #16). Depuis le
    # formulaire d'une commande fournisseur (« Créer > Paiement »), l'employé
    # sort l'argent du tiroir sans passer par la caisse : le paiement n'a ni
    # fiche « Facture Achat a Saisir » ni drapeau `custom_reglement_caisse`, et
    # la dépense manquait au rapport comme au solde théorique de la clôture.
    # C'est sa RÉFÉRENCE à une commande d'achat qui le désigne. Les avances nées
    # de la caisse (`caisse_depenses.po_convertir_avances`) portent déjà une
    # fiche : `deja` les garde à UNE seule ligne.
    deja = {l["name"] for l in lignes}
    avances = frappe.db.sql(
        """SELECT pe.name, pe.posting_date, pe.owner, pe.paid_amount, pe.paid_from,
                  pe.mode_of_payment, pe.reference_no, pe.party, pe.party_name,
                  GROUP_CONCAT(DISTINCT per.reference_name
                               ORDER BY per.reference_name SEPARATOR ', ') AS commandes
           FROM `tabPayment Entry` pe
           INNER JOIN `tabPayment Entry Reference` per
                   ON per.parent = pe.name
                  AND per.reference_doctype = 'Purchase Order'
           WHERE pe.docstatus = 1 AND pe.payment_type = 'Pay'
             AND pe.posting_date BETWEEN %s AND %s
           GROUP BY pe.name
           ORDER BY pe.posting_date DESC, pe.creation DESC""",
        (d1, d2), as_dict=True)
    for r in avances:
        if r.name in deja:
            continue
        deja.add(r.name)
        if r.paid_from == "Espèces - A&S":
            mode = "Espèces"
        else:
            mode = r.mode_of_payment or "Virement"
        description = " — ".join(x for x in (r.party_name or r.party,
                                             r.commandes, r.reference_no) if x)
        lignes.append({
            "name": r.name,
            "doctype": "Payment Entry",
            "date": str(r.posting_date),
            "saisi_par": noms_par_user.get(r.owner, r.owner),
            "type": TYPE_AVANCE_COMMANDE,
            "description": description,
            "mode": mode,
            "montant": flt(r.paid_amount, 3),
        })

    # la PIÈCE JOINTE de chaque écriture/paiement (le scan de la caisse) — une
    # colonne d'aperçu dans le tableau, cliquable sans ouvrir le document.
    noms = list({l["name"] for l in lignes})
    piece = {}
    if noms:
        for f in frappe.get_all(
                "File",
                filters={"attached_to_doctype": ["in", ["Journal Entry", "Payment Entry"]],
                         "attached_to_name": ["in", noms]},
                fields=["attached_to_name", "file_url"],
                order_by="creation"):
            piece.setdefault(f.attached_to_name, f.file_url)
    for l in lignes:
        l["piece"] = piece.get(l["name"])

    lignes.sort(key=lambda l: (l["date"], l["name"]), reverse=True)
    return lignes


def choisir_porteur(occurrences) -> int:
    """Sous quelle commande compter un paiement qui en règle plusieurs du rapport. `occurrences` : [{employe,
    sales_order, part, auteur}] dans l'ordre du rapport. Celle de la caisse de son AUTEUR quand il en est (il a reçu la
    pièce pour toutes), sinon la plus grosse part, sinon la première. Fonction pure."""
    for i, o in enumerate(occurrences):
        if o.get("auteur") and o.get("employe") == o.get("auteur"):
            return i
    return max(range(len(occurrences)), key=lambda i: (flt(occurrences[i].get("part")), -i))


def une_ligne_par_piece(employes, attributions=None):
    """Conserver une seule ligne dans la caisse qui reçoit la pièce. Rendre à part les encaissements
    sans vente dans cette caisse. Les commandes gardent leur part et leur état de règlement."""
    hors_commandes = []
    vus = {}
    for e in employes:
        for o in e.get("orders") or []:
            for p in o.get("payments") or []:
                vus.setdefault(p["name"], []).append((e, o, p))
    for nom, liste in vus.items():
        decision = (attributions or {}).get(nom)
        if decision is None:
            i = choisir_porteur([{"employe": e["employe"], "part": p.get("part"), "auteur": p.get("auteur")}
                                  for e, o, p in liste])
            caisse = liste[i][0]["employe"]
        else:
            caisse = decision.get("caisse")
            i = next((j for j, (e, _, _) in enumerate(liste) if caisse and e["employe"] == caisse), None)
            _, o, p = liste[0]
            if caisse and i is None and not p.get("hors_periode"):
                hors_commandes.append(dict(p, saisi_par=caisse, saisi_par_reel=p.get("auteur"),
                                            compte=decision.get("compte"), customer=o.get("customer"),
                                            customer_name=o.get("customer"), pieces=p.get("repartition") or [],
                                            vente_collegue=True, tache_technicien=decision.get("tache")))
        sous = {"commande": liste[i][1].get("sales_order") if i is not None else None, "caisse": caisse}
        if decision and decision.get("banque"):
            sous["banque"] = True
        for j, (_, o, p) in enumerate(liste):
            if j == i:
                continue
            o["payments"] = [x for x in o["payments"] if x is not p]
            o.setdefault("paiements_ailleurs", []).append(dict(p, compte_sous=sous))
    return hors_commandes


def _attribuer(employes, anciens, d1, d2):
    """Décider avant tout filtre. Une prise existante garde la priorité sur la règle du jour."""
    from customization_app import caisse_garde as G
    from customization_app import caisse_paiements as CP

    ventes = [p for e in employes for o in e["orders"] for p in o["payments"]]
    lignes = ventes + anciens["paiements"]
    liens = CP.liens([p["name"] for p in lignes])
    libres = {p["name"] for p in lignes if p["name"] not in liens and not p.get("exclu")
              and p["mode"] in CP.MODES_PHYSIQUES + G.MODES_BANQUE}
    decisions = G.attributions(libres)
    # Après le comptage, toutes les ventes d'une même pièce indiquent la caisse qui l'a vraiment prise,
    # y compris quand aucune n'appartient à cette caisse.
    for p in ventes:
        lien = liens.get(p["name"])
        if lien and p["mode"] in CP.MODES_PHYSIQUES:
            decisions[p["name"]] = lien
    a_verifier = {}
    for p in lignes:
        nom = p["name"]
        decision = decisions.get(nom)
        if not decision:
            continue
        # La saisie (celle de l'original pour une réémission) fait foi, même si la vente a été antidatée.
        reception = decision.get("reception")
        if reception:
            p["jour_reception"] = reception
            p["creation_date"] = reception
            p["hors_periode"] = not _dans_periode(reception, d1, d2)
            p["antidate"] = not p["hors_periode"] and not _dans_periode(p["date"], d1, d2)
        if not decision.get("caisse") and not decision.get("banque") and not p.get("hors_periode"):
            a_verifier[nom] = {"name": nom, "mode": p["mode"], "amount": p["amount"],
                               "date": p.get("creation_date"), "motif": decision["motif"]}

    retenus = []
    for p in anciens["paiements"]:
        nom = p["name"]
        if nom in liens:
            p["saisi_par"] = liens[nom]["caisse"]
        elif nom in decisions:
            decision = decisions[nom]
            if not decision.get("caisse") or p.get("hors_periode"):
                continue
            p.update(saisi_par=decision["caisse"], tache_technicien=decision.get("tache"))
        retenus.append(p)
    retenus.extend(une_ligne_par_piece(employes, decisions))
    anciens["paiements"] = retenus
    return liens, list(a_verifier.values())


def totaux_des_commandes(orders) -> dict:
    """{mode: montant} que la caisse compte pour ses commandes : chaque pièce une fois, sauf l'avance reçue AVANT la
    période. Fonction pure."""
    totaux = {}
    for o in orders or []:
        for p in o.get("payments") or []:
            if not a_compter(p):
                continue
            totaux[p["mode"]] = flt(totaux.get(p["mode"], 0)) + flt(p["amount"])
    return totaux


def selection_caisses(employe, employes) -> set:
    """Les caisses à montrer. PURE. `employes` : la sélection multiple de la page (liste, ou JSON d'une liste) ; vide →
    `employe` seul ; rien du tout → toutes (ensemble vide)."""
    import json

    if isinstance(employes, str):
        employes = json.loads(employes) if employes.strip() else []
    noms = {str(n).strip() for n in employes or [] if str(n or "").strip()}
    if noms:
        return noms
    employe = (employe or "").strip()
    return {employe} if employe else set()


@frappe.whitelist()
def get_data(d1, d2, employe=None, employes=None):
    """Renvoie le rapport de caisse journalière groupé par employé, pour [d1, d2].

    `employe` (nom affiché) restreint le rapport à UNE caisse : chaque employé peut
    traiter la sienne, la supervision garde « Tous ». La liste complète des noms est
    toujours retournée (`employes`) pour alimenter la liste déroulante du filtre.

    `employes` (26/11/2026, sélection multiple de la page) : plusieurs caisses à la fois — JSON d'une liste de noms.
    Avec une seule, c'est `employe`. Une vue restreinte (un employé : sa caisse seulement) l'ignore.
    """
    return _rapport(d1, d2, employe, employes)


def _rapport(d1, d2, employe=None, employes=None, *, figer=True, sans_detail_ventes=False):
    """Seul le serveur peut demander les écritures actuelles pour refaire un comptage."""
    choix_multiple = selection_caisses(None, employes)
    if len(choix_multiple) == 1:
        employe = next(iter(choix_multiple))
        choix_multiple = set()
    start_date, end_date = d1, d2
    # `employe` absent (premier chargement) -> la caisse de l'utilisateur CONNECTÉ ;
    # chaîne vide -> « Tous les employés » choisi explicitement.
    defaut_demande = employe is None
    employe = (employe or "").strip()

    employees, users = _personnel()
    modes = [m.name for m in frappe.get_all("Mode of Payment", fields=["name"], order_by="name")]

    seen_so = set()
    processed_users = set()
    result_employees = []
    grand_par_mode = {}

    def process(display_name, employee_id, user_id):
        tasks = _taches(employee_id, start_date, end_date) if employee_id else []
        tasks_by_so = {}
        for t in tasks:
            if t.get("commande_client"):
                tasks_by_so.setdefault(t["commande_client"], t)

        unbilled = _unbilled_sos(user_id, start_date, end_date)
        so_names = list(tasks_by_so.keys()) + [
            so["name"] for so in unbilled if so["name"] not in tasks_by_so
        ]

        orders = []
        for so_name in so_names:
            if so_name in seen_so:
                continue
            seen_so.add(so_name)
            meta = frappe.db.get_value(
                "Sales Order", so_name,
                ["customer", "transaction_date", "grand_total", "status", "payment_terms_template", "docstatus"],
                as_dict=True,
            )
            if not meta:
                continue
            order = _build_order(so_name, tasks_by_so.get(so_name), meta,
                                 d1=start_date, d2=end_date)
            orders.append(order)

        if not orders:
            return

        # tri : commandes en alerte / tâche open d'abord, puis par date décroissante
        orders.sort(key=lambda o: (0 if (o["task_open"] or o["alert"]) else 1, o["date"]), reverse=False)

        # Les totaux sont calculés quand toutes les caisses sont lues (une pièce, une seule ligne : ci-dessous).
        result_employees.append({
            "employe": display_name,
            "orders": orders,
            "totaux_par_mode": {},
            "total": 0.0,
            "nb_commandes": len(orders),
        })

    if defaut_demande:
        employe = _ma_caisse(employees, users) or ""

    # Visibilité (04/10/2026) : hors responsables de collecte, délégués en période et direction,
    # chacun ne voit QUE sa caisse — ni « Tous les employés », ni celle d'un collègue.
    from customization_app.caisse_collecte import peut_voir_toutes_les_caisses
    # `caisse_vue_complete` (drapeau serveur, jamais venu du navigateur) : l'état des caisses calcule
    # l'activité de toutes les caisses puis ne rend à l'employé que la sienne.
    restreint = not peut_voir_toutes_les_caisses() and not frappe.flags.get("caisse_vue_complete")
    # Responsable sous-traitant sans autre droit : sa caisse + celles des sous-traitants (31/10/2026).
    from customization_app.caisse_collecte import perimetre_sous_traitants
    perimetre = perimetre_sous_traitants() if restreint else set()
    if restreint and employe not in perimetre:
        employe = _ma_caisse(employees, users) or "—"
    if restreint:
        choix_multiple = set()
    # Plusieurs caisses (26/11/2026) : `employe` reste vide (aucune clôture d'UNE caisse ne s'applique), le filtre de
    # restitution les garde toutes.
    if choix_multiple:
        employe = ""
    garder = (lambda nom: nom in choix_multiple) if choix_multiple else ((lambda nom: nom == employe) if employe else None)

    # La liste déroulante du filtre montre TOUT le monde, même quand on filtre.
    # Déduplication par COMPTE et non par nom : Economiq a deux fiches aux orthographes
    # différentes (« Economic … » côté Employé, « Economiq … » côté User) — un User déjà
    # porté par une fiche Employé n'entre pas une seconde fois.
    # 26/11/2026 : sans les comptes techniques (assistants du MCP), ni les employés partis avant la période affichée ;
    # la caisse en cours de consultation reste toujours dans la liste.
    roles = _avec_role_caisse(users)
    noms_disponibles = noms_du_selecteur(employees, users, roles, start_date)
    tous_noms = set(noms_du_selecteur(employees, users, {u.name for u in users}))
    for nom in ({employe} if employe and employe != "—" else set()) | choix_multiple:
        if nom not in noms_disponibles and nom in tous_noms:
            noms_disponibles = sorted(noms_disponibles + [nom])
    if restreint:
        noms_disponibles = sorted(({employe} if employe != "—" else set()) | perimetre)

    # ⚠️ ANTI-DOUBLE-COMPTAGE : on traite TOUTES les caisses, même filtré — la
    # liste d'exclusion des « anciennes commandes » doit connaître les paiements
    # des commandes de TOUS les employés. Le filtre ne joue qu'à la restitution.
    if not sans_detail_ventes:
        for emp in employees:
            process(emp.employee_name, emp.employee_id, emp.user_email)
            if emp.user_email:
                processed_users.add(emp.user_email)

        for u in users:
            if u.name in processed_users:
                continue
            processed_users.add(u.name)
            process(u.full_name, None, u.name)

    # Sans le détail des ventes, la liste d'exclusion est vide. La même lecture en lot
    # couvre alors TOUS les encaissements des comptes physiques de la société. La garde
    # retrouve les commandes, les tâches et la première réception comme sur la page.
    # Les comptes propres aux sous-traitants exigent le détail (voir ma_caisse).
    seen_pes = {p["name"] for e in result_employees for o in e["orders"] for p in o["payments"]}
    anciens = _paiements_anciennes_commandes(start_date, end_date, seen_pes)
    liens, a_verifier = _attribuer(result_employees, anciens, start_date, end_date)
    for e in result_employees:
        e["totaux_par_mode"] = totaux_des_commandes(e["orders"])
        e["total"] = total_encaisse(e["totaux_par_mode"])
        for m, v in e["totaux_par_mode"].items():
            grand_par_mode[m] = flt(grand_par_mode.get(m, 0)) + flt(v)

    # Un paiement pris par une clôture ne compte QUE dans la caisse et le jour de celle-ci ; ceux qu'une clôture de
    # la période a repris (saisis après le comptage de leur jour) y apparaissent (25/11/2026, caisse_paiements).
    from customization_app.caisse_paiements import appliquer_clotures
    comptages = appliquer_clotures(result_employees, anciens, grand_par_mode, start_date, end_date, employe or None,
                                    figer=figer, lien_de=liens)
    # Une copie bancaire postérieure au comptage n'est pas une avance.
    for e in result_employees:
        for o in e["orders"]:
            avances = [p for p in o["payments"] + o.get("paiements_ailleurs", [])
                       if p["hors_periode"] and not p.get("hors_comptage")
                       and (p["creation_date"] or p["date"]) < str(start_date)]
            o["avance_anterieure"] = {"total": flt(sum(p["part"] for p in avances), 3),
                                      "modes": sorted({p["mode"] or "?" for p in avances})}

    # La restitution suit le filtre ; les totaux globaux sont recalculés sur le
    # sous-ensemble (grand_par_mode a accumulé TOUTES les caisses ci-dessus).
    if garder:
        comptages = [c for c in comptages if garder(c["caisse"])]
        result_employees = [e for e in result_employees if garder(e["employe"])]
        grand_par_mode = {}
        for e in result_employees:
            for m_, v_ in e["totaux_par_mode"].items():
                grand_par_mode[m_] = flt(grand_par_mode.get(m_, 0)) + flt(v_)
    # L'encaisseur peut n'avoir aucune commande dans la période.
    if garder:
        anciens["paiements"] = [p for p in anciens["paiements"]
                                if garder(p.get("saisi_par") or "—")]
        par_mode_filtre = {}
        for p in anciens["paiements"]:
            if not a_compter(p):
                continue
            m = p["mode"] or "—"
            par_mode_filtre[m] = flt(par_mode_filtre.get(m, 0)) + flt(p["amount"])
        anciens["par_mode"] = par_mode_filtre
        anciens["total"] = total_encaisse(par_mode_filtre)

    # Les encaissements sans commande dans cette caisse comptent aussi dans le récapitulatif.
    anciens_par_emp = {}
    for p in anciens["paiements"]:
        if not a_compter(p):
            continue
        emp = p["saisi_par"] or "—"
        mode = p["mode"] or "—"
        anciens_par_emp.setdefault(emp, {})
        anciens_par_emp[emp][mode] = flt(anciens_par_emp[emp].get(mode, 0)) + flt(p["amount"])
        grand_par_mode[mode] = flt(grand_par_mode.get(mode, 0)) + flt(p["amount"])

    # récap : modes réellement utilisés
    used_modes = [m for m in modes if flt(grand_par_mode.get(m, 0)) != 0]
    # inclure d'éventuels modes hors liste standard
    for m in grand_par_mode:
        if m and m not in used_modes and flt(grand_par_mode[m]) != 0:
            used_modes.append(m)

    recap_par_employe = []
    seen_emp = set()
    for e in result_employees:
        extra = anciens_par_emp.get(e["employe"], {})
        par_mode = {m: flt(e["totaux_par_mode"].get(m, 0)) + flt(extra.get(m, 0))
                    for m in used_modes}
        total = total_encaisse(par_mode)
        seen_emp.add(e["employe"])
        if any(par_mode.values()):
            recap_par_employe.append({
                "employe": e["employe"],
                "total": total,
                "par_mode": par_mode,
                "anciens": total_encaisse(extra),
            })
    # employés qui n'ont QUE des encaissements d'anciennes commandes
    for emp, modes_emp in anciens_par_emp.items():
        if emp in seen_emp:
            continue
        par_mode = {m: flt(modes_emp.get(m, 0)) for m in used_modes}
        recap_par_employe.append({
            "employe": emp,
            "total": total_encaisse(par_mode),
            "par_mode": par_mode,
            "anciens": total_encaisse(par_mode),
        })
    recap_par_employe.sort(key=lambda x: x["total"], reverse=True)

    # Les DÉPENSES de la caisse : attribuées à leur auteur, filtrées comme le reste.
    noms_par_user = {e.user_email: e.employee_name for e in employees if e.user_email}
    for u in users:
        noms_par_user.setdefault(u.name, u.full_name)
    depenses = _depenses_caisse(start_date, end_date, noms_par_user)
    if garder:
        # La caisse d'une dépense : celle du PAYEUR quand un collègue a payé (24/11/2026), sinon celle de la saisie.
        depenses = [l for l in depenses if garder(l.get("caisse") or l["saisi_par"])]
    depenses_par_mode = {}
    for l in depenses:
        depenses_par_mode[l["mode"]] = flt(depenses_par_mode.get(l["mode"], 0)) + l["montant"]

    if a_verifier:
        from customization_app.caisse_cloture import _est_direction
        if restreint or not _est_direction():
            a_verifier = []
    return {
        "periode": {"d1": start_date, "d2": end_date},
        "a_verifier": a_verifier,
        "employe": employe or None,
        "employes": noms_disponibles,
        "employes_choisis": sorted(choix_multiple) if choix_multiple else ([employe] if employe and employe != "—" else []),
        "restreint": restreint,
        "comptages": comptages,
        # Information bancaire indépendante des prises figées et de l’activité à collecter.
        "cartes": None if sans_detail_ventes else _cartes_saisies(start_date, end_date, employees, users, roles, garder),
        "anciens": anciens,
        "depenses": {"lignes": depenses,
                     "total": flt(sum(l["montant"] for l in depenses)),
                     "par_mode": depenses_par_mode},
        "modes": used_modes,
        "employees": result_employees,
        "recap": {
            "modes": used_modes,
            "par_employe": recap_par_employe,
            "par_mode": {m: flt(grand_par_mode.get(m, 0)) for m in used_modes},
            "grand_total": total_encaisse(grand_par_mode),
            "modes_non_encaisses": MODES_NON_ENCAISSES,
        },
    }


@frappe.whitelist()
def exclure_ancien_paiement(pe, exclure):
    """Exclut (ou réintègre) un paiement d'ancienne commande de la caisse —
    typiquement une CORRECTION DE SAISIE qui n'est pas de l'argent entré ce
    jour. Le drapeau vit sur la Payment Entry (custom_exclu_caisse), la
    décision est tracée en commentaire sur la pièce."""
    frappe.only_for(("System Manager", "Accounts Manager", "Accounts User",
                     "Sales Manager", "Sales User"))
    exclure = 1 if frappe.utils.cint(exclure) else 0
    frappe.db.set_value("Payment Entry", pe, "custom_exclu_caisse", exclure,
                        update_modified=False)
    frappe.get_doc({
        "doctype": "Comment", "comment_type": "Info",
        "reference_doctype": "Payment Entry", "reference_name": pe,
        "content": ("Exclu de la caisse journalière par {0}"
                    if exclure else "Réintégré à la caisse journalière par {0}")
                   .format(frappe.session.user),
    }).insert(ignore_permissions=True)
    frappe.db.commit()
    return {"pe": pe, "exclu": exclure}
