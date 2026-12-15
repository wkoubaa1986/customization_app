"""« 🔁 Refaire » une dépense de caisse : la saisie est DÉFAITE EN ENTIER puis REFAITE, d'un seul geste.

Demande utilisateur du 28/11/2026 : Jamel a saisi la facture CITERNES PLAST n° 2254 en « Dépense avec facture / En
partie achat » alors que c'était une « Facture d'achat ». « ✏️ Corriger » refuse dès qu'il y a une part en stock ;
Nejib a annulé une écriture à la main, puis la commande a refusé (liée à la réception) et la réception a refusé
(commande fermée) : la saisie est restée défaite À MOITIÉ. « Propose-moi un truc qui prend en compte toutes les
subtilités de l'outil dépenses » — le sien, dans les deux sens (dépense ↔ facture d'achat).

LE GESTE
    1. `etat` — l'INVENTAIRE de tout ce que la saisie a créé (écriture, fiches, part stock, BL couverts, facture
       préparée…), et le contrôle préalable : une phrase si on ne peut pas défaire, et qui doit agir d'abord.
       Rien n'est écrit.
    2. La fenêtre de saisie se rouvre comme pour une saisie NEUVE (photo d'origine reprise, autre type proposé) :
       l'employé analyse, vérifie, enregistre.
    3. `refaire` — dans UNE transaction : tout est défait dans l'ordre inverse de la saisie, puis `creer` rejoue la
       saisie par le chemin de l'écran (mêmes contrôles, mêmes écritures). Une étape qui échoue = rien n'a bougé.

CE QUI EST DÉFAIT (dans cet ordre)
    dépense   : BL couverts rouverts (caisse_bl) ; part stock — écriture de solde / de financement, réception,
                commande, fiche de la part ; écriture de dépense, fiche « Dépense à payer ».
    facture   : facture d'achat PRÉPARÉE par la caisse (brouillon) supprimée, BL qu'elle facturait rendus à la file ;
                réceptions et commandes nées avec elle (BL jamais saisis) annulées ; écriture d'avance, fiche.
    partout   : ligne de la file des certificats de retenue (jamais émise), puis l'écriture elle-même.
    Une saisie déjà à moitié défaite à la main (pièce déjà annulée) se termine : chaque étape regarde l'état réel.

CE QUI SUIT
    - la caisse : la nouvelle écriture est saisie AU NOM de l'auteur d'origine (elle reste dans SA caisse) ; la caisse
      payeuse désignée à l'origine est gardée ; qui a refait est écrit dans la remarque et dans la trace ;
    - la banque : les mouvements rattachés à l'ancienne écriture passent sur la nouvelle ;
    - l'accord préalable : reporté sur la nouvelle écriture, jamais redemandé ;
    - la date : celle du jour (comme « Corriger ») — la même journée quand on refait le jour même.

ON REFUSE (une pièce AVAL dépend de la saisie — on dit laquelle)
    facture d'achat validée, ou brouillon que la caisse n'a pas préparé ; règlement passé depuis ; traite (ordre de
    paiement) ; certificat de retenue émis sur TEJ ; article déjà sorti du stock ; réception déjà facturée ; pièce
    déjà partie chez le comptable (dossier du mois envoyé) ; paiement fractionné.

⚠️ LES FICHIERS JOINTS NE REVIENNENT PAS AVEC LA BASE. Supprimer une pièce efface son scan SUR LE DISQUE, et
    l'annulation de la transaction ne le remet pas (essai du 28/11/2026 : les scans de la facture avaient disparu
    après un essai annulé). `refaire` garde donc en mémoire le contenu des fichiers des pièces qu'il supprime et les
    réécrit si la nouvelle saisie échoue (`_fichiers` / `_remettre`).

QUI
    L'auteur, le jour même, tant que la caisse du jour n'est pas comptée ; ensuite la direction et les responsables
    de collecte (ceux qui voient toutes les caisses)."""

import json

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate

FICHE = "Facture Achat a Saisir"
DEPENSE = "Depense A Payer"
MARQUE_PREPAREE = "Préparée par la caisse"
TYPE_ACHAT = "Facture d'achat"


# ════════════════════════════════════════════════════════════════════════ pur
def autre_type(type_depense: str) -> str:
    """Le type que la fenêtre propose quand on refait : l'autre des deux types facturés. PUR."""
    return {"Dépense avec facture": TYPE_ACHAT, TYPE_ACHAT: "Dépense avec facture"}.get(
        type_depense or "", "Dépense avec facture")


def motif_droit(est_responsable: bool, est_auteur: bool, meme_jour: bool, cloture: str | None, auteur_nom: str) -> str:
    """Pourquoi CETTE personne ne peut pas refaire cette saisie — "" si elle le peut. PUR."""
    if est_responsable:
        return ""
    if not est_auteur:
        return _("Cette dépense a été saisie par {0} : c'est à {0} de la refaire le jour même, sinon à un responsable "
                 "de collecte ou à la direction.").format(auteur_nom)
    if not meme_jour:
        return _("Cette dépense n'est pas d'aujourd'hui : demandez à un responsable de collecte ou à la direction de "
                 "la refaire.")
    if cloture:
        return _("La caisse de ce jour est déjà comptée ({0}) : demandez à un responsable de collecte ou à la "
                 "direction de refaire cette dépense.").format(cloture)
    return ""


def motif_refus(inv: dict) -> str:
    """Pourquoi cette saisie ne se défait pas — "" si elle le peut. PUR : `inv` est l'inventaire lu."""
    infos = inv.get("infos") or {}
    if not inv.get("origine"):
        return _("Cette écriture n'a pas été saisie depuis la caisse.")
    if cint(inv.get("docstatus")) != 1:
        return _("L'écriture n'est pas validée (ou déjà annulée).")
    if not infos.get("type_depense"):
        return _("Le type de cette dépense n'est pas lisible sur l'écriture : elle ne se refait pas ici.")
    if infos.get("fractionne"):
        return _("Paiement fractionné : cette dépense ne se refait pas ici (voir le comptable).")
    if inv.get("ordre_traite"):
        return _("Cette dépense a été réglée par traite : annulez d'abord son ordre de paiement.")
    if inv.get("certificat") == "Émis":
        return _("Le certificat de retenue à la source a déjà été émis sur TEJ : il faut l'annuler avant de refaire "
                 "la saisie.")
    if inv.get("dossier_envoye"):
        return _("Le dossier comptable de {0} est déjà parti chez le comptable avec cette pièce : voyez-le avec lui "
                 "avant de la refaire.").format(inv["dossier_envoye"])
    dep = inv.get("depense") or {}
    if dep.get("reglement_journal_entry") and dep.get("reglement_journal_entry") != inv.get("je"):
        return _("Cette dépense a été réglée depuis par {0} : le règlement est à défaire d'abord.").format(
            dep["reglement_journal_entry"])
    part = inv.get("part")
    if part:
        if part.get("purchase_invoice"):
            return _("La part en stock de cette dépense est déjà sur la facture d'achat {0} : voir le comptable.").format(
                part["purchase_invoice"])
        motif = _motif_receptions(part.get("receptions"))
        if motif:
            return motif
    fiche = inv.get("fiche")
    if fiche:
        if fiche.get("paiements"):
            return _("Cette facture a déjà un paiement ({0}) : il est à annuler d'abord, par le comptable.").format(
                ", ".join(fiche["paiements"]))
        if len(fiche.get("ecritures") or []) > 1:
            return _("Cette facture a plusieurs écritures de règlement ({0}) : voir le comptable.").format(
                ", ".join(fiche["ecritures"]))
        achat = inv.get("achat")
        if achat:
            if cint(achat.get("docstatus")) == 1:
                return _("La facture d'achat {0} est déjà validée : c'est sur elle que la correction se fait "
                         "(le comptable).").format(achat["purchase_invoice"])
            if cint(achat.get("docstatus")) == 0 and not achat.get("preparee_par_caisse"):
                return _("Le comptable a commencé la facture d'achat {0} (brouillon) : il la supprime d'abord, puis "
                         "vous refaites la saisie.").format(achat["purchase_invoice"])
            motif = _motif_receptions(achat.get("nouveaux"))
            if motif:
                return motif
        elif fiche.get("purchase_order") or fiche.get("purchase_receipt"):
            return _("Cette fiche a déjà une commande ou une réception ({0}) : voir le comptable.").format(
                fiche.get("purchase_order") or fiche.get("purchase_receipt"))
    return ""


def _motif_receptions(receptions) -> str:
    for r in receptions or []:
        if flt(r.get("per_billed")) > 0:
            return _("La réception {0} est déjà facturée : voir le comptable.").format(r["name"])
        manque = r.get("manque") or []
        if manque:
            m = manque[0]
            return _("L'article {0} reçu par cette saisie est déjà sorti du stock (il en reste {1} sur {2} dans {3}) : "
                     "la réception {4} ne peut plus être annulée — voir la direction.").format(
                         m["item_code"], "%g" % flt(m["reste"], 3), "%g" % flt(m["qty"], 3), m["warehouse"], r["name"])
    return ""


def phrases(inv: dict) -> list:
    """Ce qui sera défait, dit simplement — pour l'écran, avant d'enregistrer. PUR."""
    out = []
    infos = inv.get("infos") or {}
    out.append(_("L'écriture {0} ({1}, {2} DT) est annulée et remplacée.").format(
        inv.get("je"), infos.get("type_depense") or "?", _dt(infos.get("montant"))))
    for b in inv.get("bls") or []:
        out.append(_("Le BL {0} redevient « à saisir » (il n'est plus couvert par cette facture).").format(
            b.get("numero_bl") or b.get("name")))
    part = inv.get("part")
    if part:
        recus = ", ".join(r["name"] for r in part.get("receptions") or [])
        out.append(_("La part mise en stock est retirée : commande {0}{1} annulée(s) — le stock ressort, il rentrera "
                     "de nouveau si la nouvelle saisie le reçoit.").format(
                         part.get("purchase_order") or "—", _(" et réception {0}").format(recus) if recus else ""))
    achat = inv.get("achat")
    if achat:
        out.append(_("La facture d'achat {0}, préparée en brouillon, est supprimée.").format(achat["purchase_invoice"]))
        for b in achat.get("fiches_bl") or []:
            out.append(_("Le BL {0} redevient « à saisir » (sa réception reste en stock).").format(
                b.get("numero_bl") or b.get("name")))
        for r in achat.get("nouveaux") or []:
            out.append(_("La réception {0} (commande {1}), née avec cette facture, est annulée — le stock ressort.").format(
                r["name"], r.get("purchase_order") or "—"))
    if inv.get("fiche") and not achat:
        out.append(_("La fiche {0} quitte la file des factures d'achat.").format(inv["fiche"]["name"]))
    if (inv.get("depense") or {}).get("name"):
        out.append(_("La fiche de dépense {0} est supprimée.").format(inv["depense"]["name"]))
    if inv.get("mouvements"):
        out.append(_("Le paiement vu par la banque ({0} mouvement(s)) suit la nouvelle écriture.").format(
            len(inv["mouvements"])))
    if inv.get("accord"):
        out.append(_("L'accord préalable {0} suit la nouvelle écriture.").format(inv["accord"]))
    if inv.get("cloture"):
        out.append(_("⚠ La caisse de {0} du {1} est déjà comptée ({2}) : la dépense refaite sera datée d'aujourd'hui.")
                   .format(inv.get("caisse") or "?", frappe.utils.formatdate(inv.get("date")), inv["cloture"]))
    return out


def _dt(v) -> str:
    return ("%.3f" % flt(v, 3)).replace(".", ",")


# ════════════════════════════════════════════════════════════════════ lecture
def _receptions(noms, verrou=False) -> list:
    """L'état de chaque réception à annuler : facturée ? et ce qui manque en stock pour la ressortir."""
    out = []
    for nom in dict.fromkeys(n for n in noms or [] if n):
        pr = frappe.db.get_value("Purchase Receipt", nom, ["name", "docstatus", "status", "per_billed"], as_dict=True,
                                 for_update=verrou)
        if not pr:
            continue
        pr = dict(pr, manque=[], purchase_order=None)
        lignes = frappe.get_all("Purchase Receipt Item", filters={"parent": nom},
                                fields=["item_code", "warehouse", "stock_qty", "qty", "purchase_order"])
        pr["purchase_order"] = next((l.purchase_order for l in lignes if l.purchase_order), None)
        if cint(pr["docstatus"]) == 1:
            besoin = {}
            for l in lignes:
                if frappe.db.get_value("Item", l.item_code, "is_stock_item"):
                    cle = (l.item_code, l.warehouse)
                    besoin[cle] = besoin.get(cle, 0) + flt(l.stock_qty or l.qty)
            for (item, wh), qty in besoin.items():
                reste = flt(frappe.db.get_value("Bin", {"item_code": item, "warehouse": wh}, "actual_qty"))
                if reste < qty - 0.0005:
                    pr["manque"].append({"item_code": item, "warehouse": wh, "qty": qty, "reste": reste})
        out.append(pr)
    return out


def _receptions_de_la_commande(po) -> list:
    if not po:
        return []
    return [r[0] for r in frappe.db.sql(
        """select distinct parent from `tabPurchase Receipt Item` where purchase_order = %s and docstatus = 1""", po)]


def inventaire(journal_entry: str, verrou: bool = False) -> dict:
    """Tout ce que la saisie de cette écriture de caisse a créé, dans l'état où il est AUJOURD'HUI. Lecture seule."""
    from customization_app import caisse_bl as B, caisse_depenses as C

    je = frappe.get_doc("Journal Entry", journal_entry)
    infos = C.lire_saisie(je.cheque_no, je.user_remark,
                          [{"account": a.account, "debit": flt(a.debit_in_account_currency),
                            "credit": flt(a.credit_in_account_currency)} for a in je.accounts])
    infos["name"] = je.name
    inv = {"je": je.name, "docstatus": je.docstatus, "date": str(je.posting_date), "auteur": je.owner,
           "origine": (je.cheque_no or "").startswith((C.PREFIXE_CAISSE, C.PREFIXE_A_PAYER)), "infos": infos,
           "payeur": C.payeur_de_remarque(je.user_remark), "fiche": None, "depense": None, "part": None, "bls": [],
           "achat": None}
    inv["caisse"] = inv["payeur"] or C.caisse_de_l_utilisateur(je.owner)

    dep = frappe.db.get_value(DEPENSE, {"journal_entry": je.name},
                              ["name", "statut", "reglement_journal_entry", "purchase_order", "fiche_achat",
                               "date_facture", "compte_charge"], as_dict=True, for_update=verrou)
    if dep:
        inv["depense"] = dict(dep)
        inv["bls"] = [dict(b) for b in B._bls_soldes(frappe.get_doc(DEPENSE, dep.name))]
        if dep.fiche_achat or dep.purchase_order:
            f = frappe.db.get_value(FICHE, dep.fiche_achat, ["name", "statut", "journal_entry", "purchase_order",
                                                             "purchase_receipt", "purchase_invoice"],
                                    as_dict=True, for_update=verrou) if dep.fiche_achat else None
            po = dep.purchase_order or (f.purchase_order if f else None)
            recus = _receptions_de_la_commande(po) + ([f.purchase_receipt] if f and f.purchase_receipt else [])
            ecriture = f.journal_entry if f else None
            inv["part"] = {
                "fiche": f.name if f else None, "purchase_order": po,
                "po_docstatus": frappe.db.get_value("Purchase Order", po, "docstatus") if po else None,
                "purchase_invoice": f.purchase_invoice if f else None,
                "journal_entry": ecriture if ecriture and frappe.db.exists("Journal Entry", ecriture) else None,
                "receptions": [r for r in _receptions(recus, verrou) if cint(r["docstatus"]) == 1]}

    fiche = frappe.db.get_value(FICHE, {"journal_entry": je.name},
                                ["name", "statut", "supplier", "purchase_invoice", "purchase_order", "purchase_receipt",
                                 "journal_entry", "journal_entries", "payment_entry", "payment_entries", "est_bl",
                                 "date_facture", "depense_a_payer", "mode_paiement"], as_dict=True, for_update=verrou)
    if fiche and not fiche.depense_a_payer:
        jes, pes = C._pieces_de_fiche(fiche)
        inv["fiche"] = dict(fiche, ecritures=[j for j in jes if frappe.db.exists("Journal Entry", j)],
                            paiements=[p for p in pes if frappe.db.get_value("Payment Entry", p, "docstatus") == 1])
        if fiche.purchase_invoice and frappe.db.exists("Purchase Invoice", fiche.purchase_invoice):
            pi = fiche.purchase_invoice
            preparee = bool(frappe.db.exists("Comment", {
                "reference_doctype": "Purchase Invoice", "reference_name": pi,
                "content": ["like", "%" + MARQUE_PREPAREE + "%"]}))
            recus = [r[0] for r in frappe.db.sql(
                """select distinct purchase_receipt from `tabPurchase Invoice Item`
                   where parent = %s and ifnull(purchase_receipt, '') != ''""", pi)]
            fiches_bl = frappe.get_all(FICHE, filters={"purchase_invoice": pi, "name": ["!=", fiche.name]},
                                       fields=["name", "numero_bl", "purchase_receipt", "statut"])
            avec_fiche = {b.purchase_receipt for b in fiches_bl if b.purchase_receipt}
            inv["achat"] = {"purchase_invoice": pi,
                            "docstatus": frappe.db.get_value("Purchase Invoice", pi, "docstatus"),
                            "preparee_par_caisse": preparee, "fiches_bl": [dict(b) for b in fiches_bl],
                            # Nées AVEC la facture (BL jamais saisi) : ni fiche à elles, ni fiche sur leur commande.
                            "nouveaux": [r for r in _receptions([n for n in recus if n not in avec_fiche], verrou)
                                         if cint(r["docstatus"]) == 1 and not frappe.db.get_value(
                                             "Purchase Order", r["purchase_order"], "custom_fiche_caisse")]}

    inv["ordre_traite"] = bool(frappe.db.table_exists("BRS Ordre de Paiement") and frappe.db.exists(
        "BRS Ordre de Paiement", {"source_regle": C.SOURCE_ORDRE_TRAITE, "periode": ["like", "%s|%%" % je.name]}))
    inv["certificat"] = None
    try:
        from bank_retenue_sync.tej import emis_journal as E

        inv["certificat"] = frappe.db.get_value(E.DOCTYPE, je.name, "statut")
    except Exception:
        pass
    inv["mouvements"] = frappe.get_all("BRS Bank Movement", filters={"document_type": "Journal Entry",
                                                                     "document_name": je.name}, pluck="name") \
        if frappe.db.table_exists("BRS Bank Movement") else []
    inv["accord"] = frappe.db.get_value("Accord Depense Caisse", {"journal_entry": je.name}, "name") \
        if frappe.db.table_exists("Accord Depense Caisse") else None
    inv["cloture"] = _cloture(inv["caisse"], je.posting_date)
    inv["dossier_envoye"] = _dossier_envoye(je.posting_date)
    return inv


def _cloture(caisse, date) -> str | None:
    """La caisse de ce jour est-elle déjà comptée (validée, ou comptée en attente de collecte) ?"""
    if not caisse:
        return None
    from customization_app import caisse_collecte as CC

    return (frappe.db.get_value("Cloture Caisse", {"caisse": caisse, "date_cloture": getdate(date), "docstatus": 1}, "name")
            or frappe.db.get_value("Cloture Caisse", {"caisse": caisse, "date_cloture": getdate(date), "docstatus": 0,
                                                      "statut": ["in", CC.STATUTS_EN_ATTENTE]}, "name"))


def _dossier_envoye(date) -> str | None:
    """Le mois de cette écriture est-il déjà parti chez le comptable (bank_retenue_sync) ?"""
    if not frappe.db.table_exists("BRS Dossier Mensuel"):
        return None
    mois = str(getdate(date))[:7]
    return mois if frappe.db.get_value("BRS Dossier Mensuel", mois, "statut") == "Envoyé" else None


def _motif(inv: dict) -> str:
    from customization_app import caisse_collecte as CC

    return motif_refus(inv) or motif_droit(
        CC.peut_voir_toutes_les_caisses(), inv["auteur"] == frappe.session.user,
        getdate(inv["date"]) == getdate(nowdate()), inv["cloture"], frappe.utils.get_fullname(inv["auteur"]))


# ═══════════════════════════════════════════════════════════════════ l'écran
@frappe.whitelist()
def etat(journal_entry):
    """Avant de rouvrir la fenêtre : peut-on refaire cette saisie, qu'est-ce qui sera défait, et de quoi la
    pré-remplir (dont les photos d'origine, pour que l'analyse reparte de la même pièce). Rien n'est écrit."""
    from customization_app import caisse_depenses as C

    frappe.only_for(C.ROLES)
    inv = inventaire(journal_entry)
    motif = _motif(inv)
    out = dict(inv["infos"], motif_refus=motif, a_defaire=phrases(inv), caisse=inv["caisse"],
               auteur=frappe.utils.get_fullname(inv["auteur"]), type_propose=autre_type(inv["infos"].get("type_depense")),
               supplier=(inv["fiche"] or {}).get("supplier"),
               date_facture=str((inv["fiche"] or inv["depense"] or {}).get("date_facture") or "") or None)
    if not motif:
        je = frappe.get_doc("Journal Entry", journal_entry)
        out["photo_facture"], out["photo_cheque"] = C._photos_de_l_ecriture(je, inv["fiche"])
    return out


# ════════════════════════════════════════════════════════════════════ défaire
def _annuler_ecriture(nom, supprimer=True):
    """Annule (si elle est encore validée) puis supprime une écriture de la caisse — comme `corriger`."""
    if not nom or not frappe.db.exists("Journal Entry", nom):
        return
    je = frappe.get_doc("Journal Entry", nom)
    if je.docstatus == 1:
        je.flags.ignore_permissions = True
        je.flags.ignore_links = True
        je.cancel()
    if supprimer:
        try:
            from bank_retenue_sync.tej import emis_journal as E

            if frappe.db.exists(E.DOCTYPE, nom):
                frappe.delete_doc(E.DOCTYPE, nom, ignore_permissions=True, force=True)
        except ImportError:
            pass
        frappe.delete_doc("Journal Entry", nom, ignore_permissions=True, force=True)


def _annuler_reception(nom, trace):
    """Annule une réception, sa commande rouverte d'abord (ERPNext refuse d'annuler la réception d'une commande
    fermée) — puis la commande, si plus rien n'y est reçu."""
    pr = frappe.get_doc("Purchase Receipt", nom)
    po_nom = next((l.purchase_order for l in pr.items if l.purchase_order), None)
    if po_nom and frappe.db.get_value("Purchase Order", po_nom, "status") == "Closed":
        po = frappe.get_doc("Purchase Order", po_nom)
        po.flags.ignore_permissions = True
        po.update_status("Submitted")
    if pr.docstatus == 1:
        if pr.status == "Closed":
            pr.flags.ignore_permissions = True
            pr.update_status("Submitted")
            pr.reload()
        pr.flags.ignore_permissions = True
        pr.cancel()
        pr.add_comment("Info", trace)
    return po_nom


def _annuler_commande(nom, trace):
    if not nom or not frappe.db.exists("Purchase Order", nom):
        return
    po = frappe.get_doc("Purchase Order", nom)
    if po.docstatus != 1:
        return
    if _receptions_de_la_commande(nom):
        return          # une autre réception validée vit encore sur cette commande : elle reste
    if po.status == "Closed":
        po.flags.ignore_permissions = True
        po.update_status("Submitted")
        po.reload()
    po.flags.ignore_permissions = True
    po.cancel()
    po.add_comment("Info", trace)


def defaire(inv: dict) -> list:
    """Défait TOUT ce que l'inventaire décrit, dans l'ordre inverse de la saisie. Sans valider la transaction :
    l'appelant enchaîne la nouvelle saisie — tout ou rien. → ce qui a été fait, en phrases courtes (la trace)."""
    from customization_app import caisse_bl as B

    faits = []
    trace = _("↩ Annulée : la saisie de caisse {0} est refaite par {1}.").format(inv["je"], frappe.session.user)
    dep, part, fiche, achat = inv.get("depense"), inv.get("part"), inv.get("fiche"), inv.get("achat")

    if dep:
        rouverts = B.rouvrir_sans_valider(dep["name"])
        if rouverts:
            faits.append(_("BL rouverts : {0}").format(", ".join(rouverts)))
    if part:
        # L'écriture de solde (ou de financement) d'abord annulée ; supprimée une fois sa fiche partie.
        _annuler_ecriture(part.get("journal_entry"), supprimer=False)
        commandes = [part.get("purchase_order")]
        for r in part.get("receptions") or []:
            commandes.append(_annuler_reception(r["name"], trace))
            faits.append(_("réception {0} annulée").format(r["name"]))
        for po in dict.fromkeys(c for c in commandes if c):
            _annuler_commande(po, trace)
            faits.append(_("commande {0} annulée").format(po))
        frappe.db.set_value(DEPENSE, dep["name"], {"fiche_achat": None, "purchase_order": None}, update_modified=False)
        if part.get("fiche"):
            frappe.db.set_value(FICHE, part["fiche"], {"journal_entry": None, "depense_a_payer": None},
                                update_modified=False)
            frappe.delete_doc(FICHE, part["fiche"], force=True, ignore_permissions=True)
            faits.append(_("fiche de la part stock {0} supprimée").format(part["fiche"]))
        if part.get("journal_entry"):
            _annuler_ecriture(part["journal_entry"])
            faits.append(_("écriture de la part stock {0} supprimée").format(part["journal_entry"]))

    if achat:
        pi = achat["purchase_invoice"]
        for nom in [fiche["name"]] + [b["name"] for b in achat.get("fiches_bl") or []]:
            frappe.db.set_value(FICHE, nom, "purchase_invoice", "", update_modified=False)
        for b in achat.get("fiches_bl") or []:
            frappe.get_doc(FICHE, b["name"]).add_comment(
                "Comment", _("↩ Plus facturé par {0} : la saisie de cette facture est refaite par {1}.").format(
                    pi, frappe.session.user))
        frappe.delete_doc("Purchase Invoice", pi, force=True, ignore_permissions=True)
        faits.append(_("facture d'achat préparée {0} supprimée").format(pi))
        commandes = []
        for r in achat.get("nouveaux") or []:
            commandes.append(_annuler_reception(r["name"], trace))
            faits.append(_("réception {0} annulée").format(r["name"]))
        for po in dict.fromkeys(c for c in commandes if c):
            _annuler_commande(po, trace)
            faits.append(_("commande {0} annulée").format(po))

    # L'écriture de caisse elle-même, puis ses fiches.
    je = frappe.get_doc("Journal Entry", inv["je"])
    je.flags.ignore_permissions = True
    je.flags.ignore_links = True
    je.cancel()
    if fiche:
        frappe.db.set_value(FICHE, fiche["name"], {"journal_entry": None, "journal_entries": ""}, update_modified=False)
        frappe.delete_doc(FICHE, fiche["name"], force=True, ignore_permissions=True)
        faits.append(_("fiche {0} supprimée").format(fiche["name"]))
    if dep:
        frappe.db.set_value(DEPENSE, dep["name"], {"journal_entry": None, "reglement_journal_entry": None},
                            update_modified=False)
        frappe.delete_doc(DEPENSE, dep["name"], force=True, ignore_permissions=True)
        faits.append(_("fiche de dépense {0} supprimée").format(dep["name"]))
    _annuler_ecriture(inv["je"])
    faits.append(_("écriture {0} supprimée").format(inv["je"]))
    return faits


# ════════════════════════════════════════════════════════════════════ refaire
def _chemin(file_url) -> str | None:
    url = (file_url or "").strip()
    if url.startswith("/private/files/"):
        return frappe.get_site_path(url.lstrip("/"))
    if url.startswith("/files/"):
        return frappe.get_site_path("public", url.lstrip("/"))
    return None


def _fichiers(inv: dict) -> dict:
    """{chemin sur le disque: contenu} des fichiers joints aux pièces que `defaire` va SUPPRIMER — à remettre si la
    suite échoue (la base revient en arrière, pas le disque)."""
    import os

    pieces = [("Journal Entry", inv["je"])]
    part, fiche, dep, achat = inv.get("part") or {}, inv.get("fiche") or {}, inv.get("depense") or {}, inv.get("achat") or {}
    pieces += [("Journal Entry", part.get("journal_entry")), (FICHE, part.get("fiche")), (FICHE, fiche.get("name")),
               (DEPENSE, dep.get("name")), ("Purchase Invoice", achat.get("purchase_invoice"))]
    out = {}
    for dt, nom in pieces:
        if not nom:
            continue
        for url in frappe.get_all("File", filters={"attached_to_doctype": dt, "attached_to_name": nom}, pluck="file_url"):
            chemin = _chemin(url)
            if chemin and chemin not in out and os.path.exists(chemin):
                with open(chemin, "rb") as fh:
                    out[chemin] = fh.read()
    return out


def _remettre(fichiers: dict) -> list:
    """Réécrit les fichiers qui ont disparu du disque. → les chemins remis."""
    import os

    remis = []
    for chemin, contenu in (fichiers or {}).items():
        if not os.path.exists(chemin):
            os.makedirs(os.path.dirname(chemin), exist_ok=True)
            with open(chemin, "wb") as fh:
                fh.write(contenu)
            remis.append(chemin)
    return remis


def _auteur_utilisable(user) -> bool:
    """La nouvelle saisie peut-elle être passée AU NOM de l'auteur d'origine (compte actif, rôle de caisse) ?"""
    from customization_app import caisse_depenses as C

    return bool(user and frappe.db.get_value("User", user, "enabled")
                and set(frappe.get_roles(user)) & set(C.ROLES))


def _pieces_remplacees(inv):
    """Les pièces de cette saisie qui disparaîtront ou seront rouvertes par defaire."""
    achat, part = inv.get("achat") or {}, inv.get("part") or {}
    autres = [(FICHE, part.get("fiche")), ("Journal Entry", part.get("journal_entry")),
              ("Purchase Invoice", achat.get("purchase_invoice"))]
    for bl in inv.get("bls") or []:
        autres.extend([(FICHE, bl["name"]), ("Journal Entry", bl.get("journal_entry"))])
    return {"origine": inv["je"], "fiche": (inv.get("fiche") or {}).get("name"),
            "depense": (inv.get("depense") or {}).get("name"),
            "exclure": {(dt, nom) for dt, nom in autres if nom}}


@frappe.whitelist(methods=["POST"])
def refaire(journal_entry, type_depense, montant, mode, compte=None, description=None, fournisseur=None, tva=0,
            taux_tva=0, numero_facture=None, date_facture=None, n_cheque=None, banque=None, photo_facture=None,
            photo_facture_nom=None, photo_cheque=None, photo_cheque_nom=None, coins_facture=None, supplier=None,
            matricule=None, paiements=None, est_bl=0, numero_bl=None, retenue=None, code_sans_photo=None,
            montant_paye=None, timbre=0, sans_retenue_confirme=0, articles_stock=None, caisse_payeur=None,
            bls_couverts=None, bls_cites=None, confirme_ecarts=0, lignes_lues=None, nouveau_fournisseur=0,
            confirmation_doublon=None):
    """Défait la saisie de `journal_entry` et la refait avec les valeurs de la fenêtre — une seule transaction."""
    from customization_app import caisse_depenses as C, caisse_doublon_facture

    frappe.only_for(C.ROLES)
    inv = inventaire(journal_entry, verrou=True)
    motif = _motif(inv)
    if motif:
        frappe.throw(motif, title=_("Cette saisie ne se refait pas ici"))
    if isinstance(paiements, str) and paiements.strip():
        frappe.throw(_("Une saisie refaite se règle par un seul moyen de paiement (comme l'originale)."))
    if type_depense not in C.TYPES:
        frappe.throw(_("Type de dépense inconnu : {0}.").format(type_depense))

    caisse_doublon_facture.verifier(type_depense, montant, numero_facture, date_facture,
                                     fournisseur, supplier, matricule, confirmation_doublon, _pieces_remplacees(inv))

    # Les photos d'origine sont lues AVANT de défaire (elles partent avec les pièces supprimées).
    je = frappe.get_doc("Journal Entry", journal_entry)
    ancienne_facture, ancien_cheque = C._photos_de_l_ecriture(je, inv["fiche"])
    if not photo_facture:
        photo_facture, coins_facture = ancienne_facture, None
    if not photo_cheque and mode in ("Chèque", C.MODE_TRAITE):
        photo_cheque = ancien_cheque
        photo_cheque_nom = photo_cheque_nom or ("%s-%s.jpg" % ("traite" if mode == C.MODE_TRAITE else "cheque",
                                                              (n_cheque or "").strip()))
    refait_par = frappe.session.user
    auteur = inv["auteur"] if _auteur_utilisable(inv["auteur"]) else refait_par
    # La caisse : celle désignée à l'écran, sinon celle d'origine (le payeur écrit, ou l'auteur).
    payeur = caisse_payeur if caisse_payeur not in (None, "") else inv["caisse"]
    ancien_type = inv["infos"].get("type_depense")

    reprise = C._Reprise(origine=inv["je"], defait=1, par=refait_par if refait_par != auteur else None,
                         dispense=bool(mode in ("Chèque", C.MODE_TRAITE) and not photo_cheque))
    # Tout ou rien, DISQUE COMPRIS : si défaire ou la nouvelle saisie échoue, la base revient en arrière et les scans
    # des pièces supprimées sont réécrits.
    fichiers = _fichiers(inv)
    try:
        faits = defaire(inv)
        frappe.set_user(auteur)
        resultat = C.creer(
            type_depense, montant, mode, compte=compte, description=description, fournisseur=fournisseur, tva=tva,
            taux_tva=taux_tva, numero_facture=numero_facture, date_facture=date_facture, n_cheque=n_cheque,
            banque=banque, photo_facture=photo_facture, photo_facture_nom=photo_facture_nom, photo_cheque=photo_cheque,
            photo_cheque_nom=photo_cheque_nom, coins_facture=coins_facture, supplier=supplier, matricule=matricule,
            paiements=None, est_bl=est_bl, numero_bl=numero_bl, retenue=retenue, code_sans_photo=code_sans_photo,
            montant_paye=montant_paye, timbre=timbre, sans_retenue_confirme=sans_retenue_confirme, reprise=reprise,
            articles_stock=articles_stock, caisse_payeur=payeur, bls_couverts=bls_couverts, bls_cites=bls_cites,
            confirme_ecarts=confirme_ecarts, lignes_lues=lignes_lues, nouveau_fournisseur=nouveau_fournisseur)
    except Exception:
        frappe.set_user(refait_par)
        frappe.db.rollback()
        _remettre(fichiers)
        raise
    frappe.set_user(refait_par)
    nouvelle = resultat.get("name")

    # La banque et l'accord préalable suivent la nouvelle écriture (elle peut manquer : facture « Pas payé »).
    if frappe.db.table_exists("BRS Bank Movement"):
        if nouvelle:
            frappe.db.sql("""update `tabBRS Bank Movement` set document_name = %s
                             where document_type = 'Journal Entry' and document_name = %s""", (nouvelle, inv["je"]))
            for m in frappe.get_all("BRS Bank Movement", filters={"lien_manuel": 1,
                                                                 "lien_pieces": ["like", "%%%s%%" % inv["je"]]},
                                    fields=["name", "lien_pieces"]):
                frappe.db.set_value("BRS Bank Movement", m.name, "lien_pieces",
                                    (m.lien_pieces or "").replace(inv["je"], nouvelle), update_modified=False)
    if inv.get("accord") and nouvelle:
        frappe.db.set_value("Accord Depense Caisse", inv["accord"], "journal_entry", nouvelle, update_modified=False)

    trace = _("🔁 Saisie refaite par {0} : {1} ({2}) remplace {3} ({4}) — défait : {5}.").format(
        refait_par, nouvelle or resultat.get("fiche") or "—", type_depense, inv["je"], ancien_type or "?",
        " ; ".join(faits))
    pieces = [("Journal Entry", nouvelle), (FICHE, resultat.get("fiche_achat"))]
    if resultat.get("fiche"):
        pieces.append((FICHE if type_depense == TYPE_ACHAT else DEPENSE, resultat["fiche"]))
    for dt, nom in pieces:
        if nom and frappe.db.exists(dt, nom):
            try:
                frappe.get_doc(dt, nom).add_comment("Info", trace)
            except Exception:
                pass
    frappe.db.commit()
    resultat.update(ancienne=inv["je"], ancien_type=ancien_type, trace=trace, defait=faits)
    return resultat
