"""Sous-traitants : des intervenants externes qui travaillent comme nos techniciens.

Décisions utilisateur du 30/10/2026
-----------------------------------
- Un sous-traitant est un EMPLOYÉ coché « Sous-traitant » (`custom_sous_traitant`), avec un
  utilisateur (rôle « Sous-traitant »), SON entrepôt (`custom_warehouse`, « Stock <Nom> - A&S »)
  et SON compte de caisse (`custom_compte_caisse`, « <Nom> - A&S ») qui reçoit espèces, chèques et
  traites. Les dettes restent les nôtres (Dettes - A&S) : virement et carte ne lui sont pas offerts.
- Il remet tout comme un employé : clôture de caisse et collecte existantes ; sa rémunération est
  réglée hors système. Ses prix sont les prix de vente standard.
- Ses interventions sont créées par le bureau (planning) ; il ne voit que les siennes ; tous nos
  utilisateurs voient son calendrier comme celui d'un employé.
- Ses transferts de stock passent par la double validation Magasin → stock ; une vérification de
  stock est planifiée (chaque semaine ou toutes les deux semaines) comme pour les techniciens.
- Economiq (partenaire historique, HR-EMP-00007) n'est PAS touché.

Ce module : la création en un geste (`creer`), la clôture mobile (`cloturer_intervention` : commande
depuis son stock + règlement + bon de livraison + tâche), la recherche dans son stock, les droits
(chaque sous-traitant ne lit que ses tâches, ses vérifications de stock et ses clôtures de caisse ; commandes et BL restent lisibles en entier, il a besoin de l’historique — 31/10/2026) et le profil pour l'écran.
"""
from __future__ import annotations

import hashlib
import json
import re

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate, nowdate

ROLE = "Sous-traitant"
#: qui administre les sous-traitants (onglet, création, couleur, désactivation) et collecte n'importe laquelle de
#: leurs caisses — décision utilisateur 31/10/2026 (donné à Wassim, Néjib et Jamel par le patch ensure_onglet_sous_traitant)
ROLE_RESPONSABLE = "Responsable sous-traitant"
SUPERVISEURS = ("System Manager", ROLE_RESPONSABLE)
CHAMP_FLAG = "custom_sous_traitant"
#: l'ÉCRAN SIMPLIFIÉ du téléphone (Ma journée, agenda, mon stock, ma caisse, clôture mobile) sans les règles
#: d'argent du sous-traitant : un technicien interne coché ici a le même écran, mais sa caisse et son stock
#: restent ceux d'un employé (décision utilisateur 10/11/2026, arrivee_employe.py).
CHAMP_ECRAN = "custom_ecran_simplifie"
CHAMP_COMPTE = "custom_compte_caisse"
CHAMP_COULEUR = "custom_couleur"
COMPTE_PARENT = "Comptes bancaires - A&S"
ENTREPOT_PARENT = "Tous les entrepôts - A&S"
PRIX_LISTE = "Vente standard"
#: la commande d'un sous-traitant : vente directe, TVA incluse dans ses prix (cf. cloture_tache / api.py)
TYPE_TRANSACTION = "Vente directe sans BL et Facture"
TAXES = "Vente Standard Sans Timbre Fiscale - A&S"
DOCTYPE_TACHE = "Tache de travail"
#: congés et récupérations : dans l'agenda du téléphone, des jours grisés, pas des interventions
TYPES_ABSENCE = ("Congé", "Jour de récupération")

#: les modes qu'il peut saisir à la clôture — pas de virement, pas de carte (décision 30/10/2026)
MODES_PERMIS = ("Espèces", "Chèque", "Traite bancaire LC", "Dette non payée")
MODES_AVEC_PIECE = ("Chèque", "Traite bancaire LC")
MODE_DETTE = "Dette non payée"
#: une dette se JUSTIFIE (décision utilisateur 31/10/2026) : un motif de cette liste + un commentaire d'au moins
#: COMMENTAIRE_MIN caractères, gardés sur la ligne d'échéancier (custom_justification_dette) et en commentaire de la commande.
MOTIFS_DETTE = ("Le client paiera plus tard (date dans le commentaire)", "Dette accordée par la direction (qui ?)",
                "Client professionnel : paiement sur facture ou virement", "Litige avec le client", "Autre")
COMMENTAIRE_MIN = 10
CHAMP_JUSTIF = "custom_justification_dette"
#: une REMISE (sur le total de la commande) se justifie de même (décision utilisateur 31/10/2026) ;
#: gardée sur la commande (custom_justification_remise) et en commentaire.
MOTIFS_REMISE = ("Geste commercial (client fidèle)", "Remise accordée par la direction (qui ?)", "Promotion en cours",
                 "Pièce reprise ou défaut constaté", "Autre")
CHAMP_JUSTIF_REMISE = "custom_justification_remise"
#: main d'œuvre proposée d'office à la clôture selon le type d'intervention (décision utilisateur 31/10/2026) ;
#: il peut la retirer ou la changer. Groupe d'articles des prestations (sans stock).
MAIN_OEUVRE = {"Installation": "M-I-OD", "Entretien": "M-E-OD", "Réparation": "M-R-OD"}
GROUPE_MAIN_OEUVRE = "Main d’œuvre"
TOLERANCE = 0.005
#: couleurs de calendrier attribuées aux sous-traitants sans couleur choisie (lisibles sur texte blanc)
PALETTE = ("#7C3AED", "#0E7490", "#B45309", "#BE185D", "#4D7C0F", "#1D4ED8", "#9F1239", "#374151")


# --------------------------------------------------------------------------- règles pures

def nom_entrepot(nom: str) -> str:
    return "Stock %s" % " ".join((nom or "").split())


def nom_compte(nom: str) -> str:
    return " ".join((nom or "").split())


def couleur_par_defaut(employe: str) -> str:
    """Toujours la même couleur pour le même employé, sans réglage."""
    h = int(hashlib.md5((employe or "").encode("utf-8")).hexdigest(), 16)
    return PALETTE[h % len(PALETTE)]


def lignes_articles(articles: list, stock: dict, prix: dict, sans_stock=()) -> tuple[list, list]:
    """Les lignes de commande depuis la saisie de l'écran. -> (lignes, erreurs). PURE.
    `articles` : [{item_code, qty}] ; `stock` : {item_code: qté dans SON entrepôt} ;
    `prix` : {item_code: prix de vente} ; `sans_stock` : les codes de prestation (main d'œuvre), jamais
    comptés dans un stock. Refus : quantité nulle, stock insuffisant, prix inconnu."""
    lignes, erreurs = [], []
    cumul: dict[str, float] = {}
    for a in articles or []:
        code, qte = (a.get("item_code") or "").strip(), flt(a.get("qty"))
        if not code:
            continue
        if qte <= 0:
            erreurs.append(_("{0} : quantité invalide.").format(code))
            continue
        cumul[code] = cumul.get(code, 0.0) + qte
        if code not in sans_stock and cumul[code] > flt(stock.get(code)) + 1e-9:
            erreurs.append(_("{0} : {1} demandé, {2} dans votre stock.").format(code, cumul[code], flt(stock.get(code))))
            continue
        if flt(prix.get(code)) <= 0:
            erreurs.append(_("{0} : pas de prix de vente — demandez au bureau.").format(code))
            continue
        lignes.append({"item_code": code, "qty": qte, "rate": flt(prix.get(code), 3)})
    if not lignes and not erreurs:
        erreurs.append(_("Aucun article."))
    return lignes, erreurs


def lignes_paiement(paiements: list, total: float, jour=None) -> tuple[list, list]:
    """L'échéancier de la commande depuis la saisie. -> (lignes, erreurs). PURE.
    `paiements` : [{mode, montant, numero, banque}]. Modes permis seulement ; chèque et traite exigent
    un numéro ; la somme doit faire le total (fractionné = plusieurs lignes)."""
    lignes, erreurs = [], []
    for p in paiements or []:
        mode, montant = (p.get("mode") or "").strip(), flt(p.get("montant"))
        if mode not in MODES_PERMIS:
            erreurs.append(_("Mode de paiement non permis : {0}.").format(mode or "?"))
            continue
        if montant <= 0:
            erreurs.append(_("{0} : montant invalide.").format(mode))
            continue
        numero = (p.get("numero") or "").strip()
        if mode in MODES_AVEC_PIECE and not numero:
            erreurs.append(_("{0} : le numéro est obligatoire.").format(mode))
            continue
        motif, commentaire = (p.get("motif") or "").strip(), " ".join((p.get("commentaire") or "").split())
        if mode == MODE_DETTE:
            if motif not in MOTIFS_DETTE:
                erreurs.append(_("Dette : choisissez pourquoi c'est une dette."))
                continue
            if len(commentaire) < COMMENTAIRE_MIN:
                erreurs.append(_("Dette : expliquez en commentaire ({0} caractères minimum).").format(COMMENTAIRE_MIN))
                continue
        # Toutes les lignes d'un paiement fractionné portent le jour J : plusieurs paiements le même jour
        # sont permis depuis le 18/11/2026 (echeances_meme_jour), plus de J+1, J+2…
        ligne = {"mode_of_payment": mode, "payment_amount": round(montant, 3),
                 "due_date": str(getdate(jour)) if jour else None}
        if mode in MODES_AVEC_PIECE:
            ligne["custom__n_chèque__transaction"] = numero
            ligne["custom_banque"] = (p.get("banque") or "").strip()
        if mode == MODE_DETTE:
            ligne[CHAMP_JUSTIF] = "%s — %s" % (motif, commentaire)
        lignes.append(ligne)
    somme = round(sum(l["payment_amount"] for l in lignes), 3)
    if not lignes:
        erreurs.append(_("Aucun règlement saisi."))
    elif abs(somme - flt(total)) > TOLERANCE:
        erreurs.append(_("Les règlements font {0}, la commande {1}.").format(somme, round(flt(total), 3)))
    return lignes, erreurs


def remise_valide(remise, total: float) -> tuple[float, str, list]:
    """La remise saisie à l'écran : {montant, motif, commentaire}. -> (montant, justification, erreurs). PURE.
    Zéro ou vide = pas de remise. Sinon : un motif de la liste, un commentaire d'au moins COMMENTAIRE_MIN
    caractères, et jamais plus que le total."""
    remise = remise or {}
    montant = round(flt(remise.get("montant")), 3)
    if montant <= 0:
        return 0.0, "", []
    erreurs = []
    if montant > flt(total) + TOLERANCE:
        erreurs.append(_("Remise : {0} dépasse le total {1}.").format(montant, round(flt(total), 3)))
    motif, commentaire = (remise.get("motif") or "").strip(), " ".join((remise.get("commentaire") or "").split())
    if motif not in MOTIFS_REMISE:
        erreurs.append(_("Remise : choisissez pourquoi vous faites une remise."))
    elif len(commentaire) < COMMENTAIRE_MIN:
        erreurs.append(_("Remise : expliquez en commentaire ({0} caractères minimum).").format(COMMENTAIRE_MIN))
    if erreurs:
        return montant, "", erreurs
    return montant, "%s — %s" % (motif, commentaire), []


# --------------------------------------------------------------------------- qui est qui

def _champs_prets() -> bool:
    return frappe.db.has_column("Employee", CHAMP_FLAG)


def sous_traitant_courant(user=None):
    """La fiche employé SOUS-TRAITANT de l'utilisateur, ou None — pour les règles d'ARGENT et de DROITS
    (caisse à son compte, période hebdomadaire, ses tâches seulement)."""
    user = user or frappe.session.user
    if not _champs_prets():
        return None
    return frappe.db.get_value("Employee", {"user_id": user, "status": "Active", CHAMP_FLAG: 1},
                               ["name", "employee_name", "custom_warehouse", CHAMP_COMPTE], as_dict=True)


def employe_courant(user=None):
    """La fiche employé de l'utilisateur qui a l'ÉCRAN SIMPLIFIÉ : sous-traitant, ou technicien coché
    « écran simplifié » (10/11/2026). Pour l'écran (Ma journée, mon stock, clôture mobile) — jamais pour l'argent."""
    user = user or frappe.session.user
    if not _champs_prets():
        return None
    filtres = {"user_id": user, "status": "Active"}
    champs = ["name", "employee_name", "custom_warehouse", CHAMP_COMPTE]
    st = frappe.db.get_value("Employee", dict(filtres, **{CHAMP_FLAG: 1}), champs, as_dict=True)
    if st or not frappe.db.has_column("Employee", CHAMP_ECRAN):
        return st
    return frappe.db.get_value("Employee", dict(filtres, **{CHAMP_ECRAN: 1}), champs, as_dict=True)


def est_sous_traitant(employe: str) -> bool:
    return bool(employe) and _champs_prets() and bool(frappe.db.get_value("Employee", employe, CHAMP_FLAG))


def _est_supervision() -> bool:
    return "System Manager" in frappe.get_roles()


def couleur_calendrier(employe: str):
    """Couleur réglée sur la fiche (`custom_couleur`) — pour TOUT employé (choisie à l'arrivée d'un technicien,
    10/11/2026) ; à défaut celle de la palette pour un sous-traitant seulement, les employés sans couleur de
    fiche gardant le barème STAFF_COLORS de api.py."""
    if not employe or not _champs_prets():
        return None
    # (werkzeug Local n'a pas de __dict__ : l'ancien setdefault levait, l'erreur était avalée par api.py et la
    #  tâche naissait GRISE — corrigé le 31/10/2026.)
    cache = getattr(frappe.local, "_couleurs_sous_traitants", None)
    if cache is None:
        cache = frappe.local._couleurs_sous_traitants = {}
    if employe not in cache:
        r = frappe.db.get_value("Employee", employe, [CHAMP_FLAG, CHAMP_COULEUR], as_dict=True)
        cache[employe] = (r.get(CHAMP_COULEUR) or (couleur_par_defaut(employe) if cint(r.get(CHAMP_FLAG)) else None)) if r else None
    return cache[employe]


# --------------------------------------------------------------------------- droits

def permission_query_conditions_tache(user=None):
    """Un sous-traitant ne liste que SES tâches (calendrier, liste, Ma journée). Les autres : les tâches des
    employés de leur liste, comme Frappe le faisait (tache_lecture — le champ est dispensé des Permissions
    utilisateur depuis le 18/11/2026 pour que la LECTURE d'une tâche soit ouverte à tous)."""
    emp = sous_traitant_courant(user)
    if emp and not _est_supervision():
        # ses tâches : celles dont il est le chef, et celles où il est en renfort (08/12/2026)
        from customization_app import renfort
        return renfort.condition_sql(emp.name)
    from customization_app import tache_lecture
    return tache_lecture.condition_liste_pour(user)


def has_permission_tache(doc, user=None, ptype=None, permission_type=None):
    """Sous-traitant : SES tâches seulement, lecture comprise. Les autres : lire toute tâche, écrire seulement
    celles des employés de leur liste (tache_lecture). `ptype` est le nom que Frappe transmet."""
    emp = sous_traitant_courant(user)
    if emp and not _est_supervision():
        from customization_app import renfort
        return renfort.est_de_l_equipe(doc, emp.name)
    from customization_app import tache_lecture
    return tache_lecture.autorise(doc, user, ptype if ptype is not None else permission_type)


def permission_query_conditions_verification(user=None):
    """Ses vérifications de stock : celles de SON entrepôt."""
    emp = sous_traitant_courant(user)
    if not emp or _est_supervision():
        return ""
    return "`tabVerification Stock`.`entrepot` = %s" % frappe.db.escape(emp.custom_warehouse or "")


def has_permission_verification(doc, user=None, permission_type=None):
    emp = sous_traitant_courant(user)
    if not emp or _est_supervision():
        return True
    return bool(emp.custom_warehouse) and doc.get("entrepot") == emp.custom_warehouse


def permission_query_conditions_cloture_caisse(user=None):
    """Ses clôtures de caisse : la caisse à son nom, ou celles qu'il a faites."""
    emp = sous_traitant_courant(user)
    if not emp or _est_supervision():
        return ""
    return "(`tabCloture Caisse`.`caisse` = {n} or `tabCloture Caisse`.`owner` = {u})".format(
        n=frappe.db.escape(emp.employee_name), u=frappe.db.escape(user or frappe.session.user))


def has_permission_cloture_caisse(doc, user=None, permission_type=None):
    emp = sous_traitant_courant(user)
    if not emp or _est_supervision():
        return True
    return doc.get("caisse") == emp.employee_name or doc.get("owner") == (user or frappe.session.user)


def boot_session(bootinfo):
    """`frappe.boot.sous_traitant` : l'écran sait d'emblée s'il parle à un sous-traitant (caisse, période).
    `frappe.boot.ecran_simplifie` : sous-traitant OU technicien à écran simplifié (navigation du téléphone)."""
    try:
        st = sous_traitant_courant()
        bootinfo.sous_traitant = ({"employe": st.name, "nom": st.employee_name, "entrepot": st.custom_warehouse}
                                  if st else None)
        emp = employe_courant()
        bootinfo.ecran_simplifie = ({"employe": emp.name, "nom": emp.employee_name, "entrepot": emp.custom_warehouse,
                                     "sous_traitant": bool(st)} if emp else None)
    except Exception:
        bootinfo.sous_traitant = None
        bootinfo.ecran_simplifie = None


# --------------------------------------------------------------------------- son stock

def _mon_stock(emp) -> dict:
    if not emp or not emp.custom_warehouse:
        return {}
    return {b.item_code: flt(b.actual_qty)
            for b in frappe.get_all("Bin", filters={"warehouse": emp.custom_warehouse, "actual_qty": [">", 0]},
                                    fields=["item_code", "actual_qty"])}


def _main_oeuvre(txt=None) -> list:
    """Les prestations (groupe Main d'œuvre) : sans stock, au prix de la liste de vente standard."""
    filtres = {"item_group": GROUPE_MAIN_OEUVRE, "disabled": 0}
    motif = "%%%s%%" % (txt or "").strip()
    items = frappe.get_all("Item", filters=filtres,
                           or_filters={"item_code": ["like", motif], "item_name": ["like", motif]} if txt else None,
                           fields=["name", "item_name", "image", "stock_uom"], order_by="item_name", limit=50)
    prix = _prix([i.name for i in items])
    return [{"item_code": i.name, "item_name": i.item_name, "image": i.image, "uom": i.stock_uom,
             "stock": None, "service": True, "prix": prix.get(i.name, 0.0)} for i in items]


def _justification(texte) -> dict:
    """« motif — commentaire » gardé sur la ligne → {motif, commentaire} pour l'écran. PURE."""
    if not texte:
        return {}
    motif, _sep, commentaire = str(texte).partition(" — ")
    return {"motif": motif.strip(), "commentaire": commentaire.strip()}


def _codes_main_oeuvre() -> set:
    return set(frappe.get_all("Item", filters={"item_group": GROUPE_MAIN_OEUVRE}, pluck="name"))


def main_oeuvre_par_defaut(type_intervention: str):
    """La ligne de main d'œuvre proposée d'office pour ce type (M-I-OD / M-E-OD / M-R-OD), ou None."""
    code = MAIN_OEUVRE.get(type_intervention or "")
    if not code or not frappe.db.exists("Item", {"name": code, "disabled": 0}):
        return None
    i = frappe.db.get_value("Item", code, ["item_name", "image", "stock_uom"], as_dict=True)
    return {"item_code": code, "item_name": i.item_name, "image": i.image, "uom": i.stock_uom, "stock": None,
            "service": True, "prix": _prix([code]).get(code, 0.0)}


def _prix(codes: list) -> dict:
    if not codes:
        return {}
    rows = frappe.get_all("Item Price", filters={"price_list": PRIX_LISTE, "item_code": ["in", codes], "selling": 1},
                          fields=["item_code", "price_list_rate"], order_by="valid_from desc")
    out = {}
    for r in rows:
        out.setdefault(r.item_code, flt(r.price_list_rate))
    return out


def _mien_ou_supervision():
    emp = employe_courant()
    if not emp:
        frappe.throw(_("Réservé aux sous-traitants et aux techniciens à écran simplifié."), frappe.PermissionError)
    return emp


@frappe.whitelist()
def profil():
    emp = employe_courant()
    return ({"employe": emp.name, "nom": emp.employee_name, "entrepot": emp.custom_warehouse,
             "compte": emp.get(CHAMP_COMPTE)} if emp else None)


@frappe.whitelist()
def rechercher_articles(txt=None, limite=30):
    """Les articles de SON stock (quantité > 0) qui correspondent au nom ou au code, avec leur prix."""
    emp = _mien_ou_supervision()
    stock = _mon_stock(emp)
    motif = "%%%s%%" % (txt or "").strip()
    items = frappe.get_all("Item", filters={"name": ["in", list(stock) or [""]], "disabled": 0},
                           or_filters={"item_code": ["like", motif], "item_name": ["like", motif]},
                           fields=["name", "item_name", "image", "stock_uom"], limit=cint(limite) or 30,
                           order_by="item_name") if stock else []
    prix = _prix([i.name for i in items])
    # Son stock d'abord, puis la main d'œuvre (prestations sans stock) qui répond à la recherche.
    return ([{"item_code": i.name, "item_name": i.item_name, "image": i.image, "uom": i.stock_uom,
              "stock": stock[i.name], "service": False, "prix": prix.get(i.name, 0.0)} for i in items]
            + _main_oeuvre(txt))


@frappe.whitelist()
def mon_stock():
    """Le résumé de son entrepôt : chaque article, sa quantité, son prix de vente, la valeur de vente."""
    emp = _mien_ou_supervision()
    stock = _mon_stock(emp)
    noms = {i.name: i for i in frappe.get_all("Item", filters={"name": ["in", list(stock) or [""]]},
                                              fields=["name", "item_name", "image"])}
    prix = _prix(list(stock))
    lignes = sorted(({"item_code": c, "item_name": noms.get(c, {}).get("item_name") or c,
                      "image": noms.get(c, {}).get("image"), "qty": q, "prix": prix.get(c, 0.0),
                      "valeur": round(q * prix.get(c, 0.0), 3)} for c, q in stock.items()),
                    key=lambda l: l["item_name"] or "")
    return {"entrepot": emp.custom_warehouse, "lignes": lignes,
            "valeur_vente": round(sum(l["valeur"] for l in lignes), 3), "nb_articles": len(lignes)}


# --------------------------------------------------------------------------- clôture

def _de_l_equipe(doc, emp) -> bool:
    """Le chef ou un technicien en renfort : n'importe qui de l'équipe mène l'intervention (08/12/2026)."""
    from customization_app import renfort
    return renfort.est_de_l_equipe(doc, emp.name if emp else None)


def _tache_a_moi(nom):
    from customization_app.cloture_partenaire import _ma_tache
    return _ma_tache(nom)


def _poser_taxes(so):
    """Les lignes de TVA du modèle, posées d'emblée : sans elles, la première passe calcule hors taxe et la
    validation suivante ajoute la TVA PAR-DESSUS des prix pourtant TTC (constaté 31/10/2026 avec une remise)."""
    if so.get("taxes") or not so.taxes_and_charges:
        return
    # Lecture du modèle sous identité système : le sous-traitant n'a pas le droit de lire les modèles de taxes.
    from customization_app.cloture_partenaire import _en_systeme
    from erpnext.controllers.accounts_controller import get_taxes_and_charges
    with _en_systeme():
        lignes = get_taxes_and_charges("Sales Taxes and Charges Template", so.taxes_and_charges) or []
    for t in lignes:
        so.append("taxes", t)


def _totaux_poses(so):
    """Les totaux tels qu'ERPNext les aura à l'enregistrement : on joue `validate` une première fois (valeurs
    manquantes, taxes, règles de prix, remise) AVANT de bâtir l'échéancier — sinon un total recalculé à
    l'insertion ne colle plus au règlement saisi (« Total Payment Amount … must be equal », 31/10/2026).
    L'échéancier qu'ERPNext pose par défaut est écarté : celui de l'écran le remplace."""
    # Sous l'identité système, comme l'insertion : ERPNext vérifie le droit de lire le compte client.
    from customization_app.cloture_partenaire import _en_systeme
    so.set("payment_schedule", [])
    with _en_systeme():
        so.run_method("validate")
    so.set("payment_schedule", [])


def _appliquer_remise(so, remise):
    """La remise de l'écran sur le total de la commande (apply_discount_on = Grand Total), justifiée ; les
    totaux sont recalculés. Sans remise : la commande n'en porte plus (une commande du bureau refaite)."""
    montant, justification, erreurs = remise_valide(remise, so.grand_total)
    if erreurs:
        frappe.throw("<br>".join(erreurs), title=_("Remise"))
    so.apply_discount_on = "Grand Total"
    so.additional_discount_percentage = 0
    so.discount_amount = montant
    if so.meta.has_field(CHAMP_JUSTIF_REMISE):
        so.set(CHAMP_JUSTIF_REMISE, justification or None)
    so.calculate_taxes_and_totals()


def _tracer_remise(so):
    if flt(so.discount_amount) > 0 and so.get(CHAMP_JUSTIF_REMISE):
        frappe.get_doc({"doctype": "Comment", "comment_type": "Info", "reference_doctype": "Sales Order",
                        "reference_name": so.name,
                        "content": _("🏷️ Remise de {0} justifiée par {1} : {2}").format(
                            frappe.format_value(so.discount_amount, {"fieldtype": "Currency"}),
                            frappe.session.user, frappe.utils.escape_html(so.get(CHAMP_JUSTIF_REMISE)))}
                       ).insert(ignore_permissions=True)


def _joindre_photos_pieces(so_name: str, paiements: list):
    """La photo de chaque chèque / traite prise sur le téléphone est jointe à la commande (fichier nommé
    par la pièce) : la trace reste lisible par le bureau et la caisse. Jamais bloquant."""
    for p in paiements or []:
        photo = p.get("photo") or ""
        if not photo.startswith("data:image/") or "," not in photo:
            continue
        try:
            entete, contenu = photo.split(",", 1)
            ext = (entete.split("/", 1)[1].split(";", 1)[0] or "jpg").replace("jpeg", "jpg")
            nom = "%s_%s.%s" % ("traite" if p.get("mode") in MODES_AVEC_PIECE[1:] else "cheque",
                                (p.get("numero") or "sans-numero").strip() or "sans-numero", ext)
            frappe.get_doc({"doctype": "File", "file_name": nom, "attached_to_doctype": "Sales Order",
                            "attached_to_name": so_name, "is_private": 1, "content": contenu, "decode": True}
                           ).insert(ignore_permissions=True)
        except Exception:
            frappe.log_error(title="Sous-traitant : photo de pièce non jointe", message=frappe.get_traceback())


def _tracer_dettes(so_name: str, echeances: list):
    """Chaque dette de l'échéancier laisse sa justification dans le fil de la commande : le bureau et la
    caisse la lisent sans ouvrir la ligne."""
    for e in echeances:
        if e.get(CHAMP_JUSTIF):
            frappe.get_doc({"doctype": "Comment", "comment_type": "Info", "reference_doctype": "Sales Order",
                            "reference_name": so_name,
                            "content": _("⚠️ Dette de {0} justifiée par {1} : {2}").format(
                                frappe.format_value(e["payment_amount"], {"fieldtype": "Currency"}),
                                frappe.session.user, frappe.utils.escape_html(e[CHAMP_JUSTIF]))}
                           ).insert(ignore_permissions=True)


def _nouvelle_commande(doc, emp, articles, paiements, remise=None):
    """La commande depuis son stock, en brouillon, sous SON identité (il en est l'auteur)."""
    from customization_app import cloture_tache as C

    if not doc.get("custom_client"):
        frappe.throw(_("Cette intervention n'a pas de client : demandez au bureau de le renseigner."))
    stock = _mon_stock(emp)
    codes = [(a.get("item_code") or "").strip() for a in articles if a.get("item_code")]
    lignes, erreurs = lignes_articles(articles, stock, _prix(codes), sans_stock=_codes_main_oeuvre())
    if erreurs:
        frappe.throw("<br>".join(erreurs), title=_("Articles"))
    pre = (C.exigences(doc.name) or {}).get("nouvelle_commande") or {}
    so = frappe.new_doc("Sales Order")
    so.update({
        "customer": doc.custom_client, "transaction_date": nowdate(),
        "delivery_date": pre.get("delivery_date") or nowdate(),
        "set_warehouse": emp.custom_warehouse, "selling_price_list": PRIX_LISTE,
        # Ses prix sont TTC (liste Vente standard) : le modèle de TVA INCLUSE, quel que soit le type
        # d'intervention — les défauts du formulaire le laissent vide sur une Installation / Livraison, et
        # ERPNext ajoutait alors la TVA par-dessus (constaté 31/10/2026).
        "custom_type_de_transaction": pre.get("custom_type_de_transaction") or TYPE_TRANSACTION,
        "taxes_and_charges": pre.get("taxes_and_charges") or TAXES,
    })
    for l in lignes:
        so.append("items", {"item_code": l["item_code"], "qty": l["qty"], "rate": l["rate"],
                            "warehouse": emp.custom_warehouse, "delivery_date": so.delivery_date})
    so.flags.ignore_permissions = True
    _poser_taxes(so)
    _totaux_poses(so)
    _appliquer_remise(so, remise)
    echeances, erreurs = lignes_paiement(paiements, so.grand_total, nowdate())
    if erreurs:
        frappe.throw("<br>".join(erreurs), title=_("Règlement"))
    so.set("payment_schedule", [])
    for e in echeances:
        e["custom_row_uid"] = frappe.generate_hash(length=12)
        so.append("payment_schedule", e)
    # ⚠️ Sous l'identité système : ERPNext vérifie le droit de LIRE le compte client (Débiteurs) à
    # l'insertion d'une commande, et `ignore_permissions` n'y change rien (cf. cloture_partenaire).
    # L'auteur reste lui : `owner` est reposé sur l'utilisateur réel, c'est ce qui dit qui a fait la commande.
    from customization_app.cloture_partenaire import _en_systeme
    reel = frappe.session.user
    with _en_systeme():
        so.insert()
        frappe.db.set_value("Sales Order", so.name, "owner", reel, update_modified=False)
    frappe.db.set_value(DOCTYPE_TACHE, doc.name, "commande_client", so.name, update_modified=False)
    _tracer_dettes(so.name, echeances)
    _joindre_photos_pieces(so.name, paiements)
    _tracer_remise(so)
    frappe.db.commit()
    return so.name


def _modifier_commande(doc, emp, articles, paiements, remise=None):
    """La commande préparée par le bureau, encore en brouillon, refaite depuis le téléphone : les lignes
    deviennent celles de l'écran (articles de SON stock, main d'œuvre), toutes sur SON entrepôt — un article
    retiré n'est simplement pas sorti de son stock —, et l'échéancier devient celui qu'il a saisi.
    Décision utilisateur 31/10/2026."""
    so = frappe.get_doc("Sales Order", doc.commande_client)
    if so.docstatus != 0:
        frappe.throw(_("La commande {0} est déjà validée : elle ne se modifie plus depuis le téléphone.").format(so.name))
    stock = _mon_stock(emp)
    codes = [(a.get("item_code") or "").strip() for a in articles if a.get("item_code")]
    lignes, erreurs = lignes_articles(articles, stock, _prix(codes), sans_stock=_codes_main_oeuvre())
    if erreurs:
        frappe.throw("<br>".join(erreurs), title=_("Articles"))
    so.set_warehouse = emp.custom_warehouse
    so.selling_price_list = PRIX_LISTE
    if not so.taxes_and_charges:
        so.taxes_and_charges = TAXES
    so.set("items", [])
    for l in lignes:
        so.append("items", {"item_code": l["item_code"], "qty": l["qty"], "rate": l["rate"],
                            "warehouse": emp.custom_warehouse, "delivery_date": so.delivery_date or nowdate()})
    so.flags.ignore_permissions = True
    _poser_taxes(so)
    _totaux_poses(so)
    _appliquer_remise(so, remise)
    echeances, erreurs = lignes_paiement(paiements, so.grand_total, nowdate())
    if erreurs:
        frappe.throw("<br>".join(erreurs), title=_("Règlement"))
    so.set("payment_schedule", [])
    for e in echeances:
        e["custom_row_uid"] = frappe.generate_hash(length=12)
        so.append("payment_schedule", e)
    from customization_app.cloture_partenaire import _en_systeme
    with _en_systeme():
        so.save()
    _tracer_dettes(so.name, echeances)
    _joindre_photos_pieces(so.name, paiements)
    _tracer_remise(so)
    frappe.db.commit()
    return so.name


@frappe.whitelist()
def cloturer_intervention(tache, articles=None, paiements=None, rapport_visite=None, remise=None):
    """Tout en un depuis le téléphone : commande depuis son stock + règlement, bon de livraison,
    puis la tâche. Si une commande est déjà liée (bureau), on ne la refait pas : on la mène au bout."""
    from customization_app import cloture_partenaire as P

    emp = _mien_ou_supervision()
    doc = _tache_a_moi(tache)
    if not _de_l_equipe(doc, emp) and not _est_supervision():
        frappe.throw(_("Cette intervention ne vous est pas affectée."), frappe.PermissionError)
    articles = json.loads(articles) if isinstance(articles, str) else (articles or [])
    paiements = json.loads(paiements) if isinstance(paiements, str) else (paiements or [])
    remise = json.loads(remise) if isinstance(remise, str) else (remise or None)

    P._verifier_photos_et_position(doc)
    etapes = []
    if not doc.commande_client:
        nom = _nouvelle_commande(doc, emp, articles, paiements, remise)
        doc.reload()
        etapes.append({"quoi": "Commande", "doc": nom, "etat": "créée depuis votre stock"})
    elif articles and frappe.db.get_value("Sales Order", doc.commande_client, "docstatus") == 0:
        # La commande du bureau, encore en brouillon : l'écran a pu la modifier (articles, main d'œuvre, règlement).
        nom = _modifier_commande(doc, emp, articles, paiements, remise)
        etapes.append({"quoi": "Commande", "doc": nom, "etat": "mise à jour depuis le téléphone"})
    with P._en_systeme():
        nom, etat = P._valider_commande(doc.commande_client)
        etapes.append({"quoi": "Commande", "doc": nom, "etat": etat})
        nom, etat = P._bon_de_livraison(doc, doc.commande_client)
        etapes.append({"quoi": "Bon de livraison", "doc": nom, "etat": etat})
    doc.reload()
    if rapport_visite:
        doc.rapport_visite = rapport_visite
    doc.status = "Completed"
    doc.save()          # les contrôles de clôture (photos, GPS, rapport) jouent comme pour tout le monde
    frappe.db.commit()
    etapes.append({"quoi": "Intervention", "doc": doc.name, "etat": "terminée"})
    return {"etapes": etapes, "tache": doc.name, "commande": doc.commande_client}


# --------------------------------------------------------------------------- commande liée, annulation

@frappe.whitelist()
def commande_liee(tache):
    """La commande que le bureau a préparée pour cette intervention, telle que le téléphone doit la montrer :
    articles (photo, quantité), règlement prévu (échéancier), total, état. Demande utilisateur 31/10/2026."""
    emp = _mien_ou_supervision()
    doc = _tache_a_moi(tache)
    if not _de_l_equipe(doc, emp) and not _est_supervision():
        frappe.throw(_("Cette intervention ne vous est pas affectée."), frappe.PermissionError)
    base = {"commande": None, "main_oeuvre": main_oeuvre_par_defaut(doc.get("custom_type_dintervention")),
            "motifs_dette": list(MOTIFS_DETTE), "motifs_remise": list(MOTIFS_REMISE), "commentaire_min": COMMENTAIRE_MIN}
    if not doc.commande_client:
        return base
    from customization_app.planning_employe import _articles
    so = frappe.get_doc("Sales Order", doc.commande_client)
    etat = {0: _("en brouillon"), 1: _("validée"), 2: _("annulée")}[cint(so.docstatus)]
    stock, services = _mon_stock(emp), _codes_main_oeuvre()
    images = {i.name: i.image for i in frappe.get_all("Item", filters={"name": ["in", [r.item_code for r in so.items] or [""]]},
                                                      fields=["name", "image"])}
    base.update({
        "commande": so.name, "docstatus": cint(so.docstatus), "etat": etat, "total": flt(so.grand_total, 3),
        "modifiable": cint(so.docstatus) == 0,
        "articles": _articles(so.name),
        # Les lignes telles que l'écran les édite : prix de la ligne, stock dans SON entrepôt, prestation ou non.
        "lignes": [{"item_code": r.item_code, "item_name": r.item_name, "qty": flt(r.qty), "prix": flt(r.rate, 3),
                    "image": images.get(r.item_code), "service": r.item_code in services,
                    "stock": None if r.item_code in services else flt(stock.get(r.item_code))} for r in so.items],
        "reglement": [dict({"mode": p.mode_of_payment, "montant": flt(p.payment_amount, 3),
                            "numero": p.get("custom__n_chèque__transaction") or "", "banque": p.get("custom_banque") or "",
                            "date": str(p.due_date or "")}, **_justification(p.get(CHAMP_JUSTIF)))
                      for p in so.payment_schedule],
        "paye": flt(sum(flt(p.paid_amount) for p in so.payment_schedule), 3),
        "remise": dict({"montant": flt(so.discount_amount, 3)}, **_justification(so.get(CHAMP_JUSTIF_REMISE)))})
    return base


@frappe.whitelist()
def annuler_intervention(tache, raison, commentaire=None):
    """Annuler SON intervention depuis le téléphone, par le même chemin que le bureau (taches_groupe.annuler :
    statut Cancelled, commentaire tracé, commande liée signalée) — sans message au client, c'est le bureau
    qui décide de le prévenir. Demande utilisateur 31/10/2026."""
    from customization_app import taches_groupe as G
    emp = _mien_ou_supervision()
    doc = _tache_a_moi(tache)
    if not _de_l_equipe(doc, emp) and not _est_supervision():
        frappe.throw(_("Cette intervention ne vous est pas affectée."), frappe.PermissionError)
    if doc.status != "Open":
        frappe.throw(_("Cette intervention est déjà {0}.").format(_("terminée") if doc.status == "Completed" else _("annulée")))
    raison = (raison or "").strip()
    if not raison:
        frappe.throw(_("Choisissez la raison de l'annulation."))
    motif = raison + ((" — " + commentaire.strip()) if (commentaire or "").strip() else "")
    frappe.db.set_value(DOCTYPE_TACHE, doc.name, "raison_annulation", raison, update_modified=False)
    res = G.annuler([doc.name], motif=motif, sms=0, email=0)
    etat = next((r["etat"] for r in res.get("resultats", []) if r["tache"] == doc.name), "?")
    if etat != "annulée":
        frappe.throw(_("Annulation impossible : {0}.").format(etat))
    return {"tache": doc.name, "etat": etat, "commande": doc.commande_client}


# --------------------------------------------------------------------------- création

def _nouveau_compte(nom: str) -> str:
    nom_c = "%s - %s" % (nom_compte(nom), frappe.get_cached_value("Company", _societe(), "abbr"))
    if frappe.db.exists("Account", nom_c):
        return nom_c
    return frappe.get_doc({"doctype": "Account", "account_name": nom_compte(nom), "parent_account": COMPTE_PARENT,
                           "account_type": "Bank", "company": _societe()}).insert(ignore_permissions=True).name


def _nouvel_entrepot(nom: str) -> str:
    nom_w = "%s - %s" % (nom_entrepot(nom), frappe.get_cached_value("Company", _societe(), "abbr"))
    if frappe.db.exists("Warehouse", nom_w):
        return nom_w
    return frappe.get_doc({"doctype": "Warehouse", "warehouse_name": nom_entrepot(nom),
                           "parent_warehouse": ENTREPOT_PARENT, "company": _societe()}).insert(ignore_permissions=True).name


def _societe() -> str:
    return frappe.db.get_value("Warehouse", ENTREPOT_PARENT, "company") or frappe.defaults.get_global_default("company")


def _inscrire_verification(entrepot: str, jour: str, heure: str, periodicite: str):
    """La ligne de Config Stock Entrepot Verification : la vérification planifiée comme pour les techniciens."""
    from customization_app import stock_entrepots as S
    if not frappe.db.exists("DocType", S.CONFIG):
        return
    cfg = frappe.get_single(S.CONFIG)
    for r in cfg.get("verifications") or []:
        if r.entrepot == entrepot:
            r.jour, r.heure, r.actif = jour, heure, 1
            if r.meta.has_field("periodicite"):
                r.periodicite = periodicite
            cfg.save(ignore_permissions=True)
            return
    ligne = {"entrepot": entrepot, "jour": jour, "heure": heure, "actif": 1}
    if frappe.get_meta(cfg.meta.get_field("verifications").options).has_field("periodicite"):
        ligne["periodicite"] = periodicite
    cfg.append("verifications", ligne)
    cfg.save(ignore_permissions=True)


@frappe.whitelist()
def creer(nom, email, mot_de_passe, telephone=None, genre="Male", date_naissance=None,
          jour_verification="Lundi", heure_verification="08:45", periodicite="Chaque semaine", couleur=None):
    """Tout en un geste : utilisateur (rôle Sous-traitant), employé, entrepôt, compte, vérification planifiée."""
    frappe.only_for(SUPERVISEURS)
    nom = " ".join((nom or "").split())
    email = (email or "").strip().lower()
    if not nom or not email or not mot_de_passe:
        frappe.throw(_("Nom, e-mail et mot de passe sont obligatoires."))
    if frappe.db.exists("User", email):
        frappe.throw(_("L'utilisateur {0} existe déjà.").format(email))
    if frappe.db.exists("Employee", {"employee_name": nom, "status": "Active"}):
        frappe.throw(_("Un employé actif s'appelle déjà {0}.").format(nom))
    if not frappe.db.exists("Role", ROLE):
        frappe.get_doc({"doctype": "Role", "role_name": ROLE, "desk_access": 1}).insert(ignore_permissions=True)

    prenom, _sep, reste = nom.partition(" ")
    user = frappe.get_doc({"doctype": "User", "email": email, "first_name": prenom, "last_name": reste or None,
                           "send_welcome_email": 0, "enabled": 1, "user_type": "System User",
                           "new_password": mot_de_passe, "mobile_no": telephone or None})
    user.flags.ignore_permissions = True
    user.insert()
    user.add_roles(ROLE)

    entrepot = _nouvel_entrepot(nom)
    compte = _nouveau_compte(nom)
    emp = frappe.get_doc({
        "doctype": "Employee", "first_name": prenom, "last_name": reste or None, "employee_name": nom,
        "gender": genre or "Male", "date_of_birth": date_naissance or "1990-01-01", "date_of_joining": nowdate(),
        "company": _societe(), "status": "Active", "user_id": email, "cell_number": telephone or None,
        "custom_warehouse": entrepot, CHAMP_FLAG: 1, CHAMP_COMPTE: compte,
        CHAMP_COULEUR: couleur or None, "create_user_permission": 0,
    })
    emp.flags.ignore_permissions = True
    emp.insert()
    _inscrire_verification(entrepot, jour_verification, heure_verification or "08:45", periodicite)
    frappe.db.commit()
    return {"utilisateur": email, "employe": emp.name, "entrepot": entrepot, "compte": compte,
            "couleur": couleur or couleur_par_defaut(emp.name)}


@frappe.whitelist()
def agenda(debut, fin):
    """Ses tâches entre deux dates, pour l'agenda mobile (jour / semaine / mois) — 31/10/2026.
    Une plage bornée à 62 jours ; les tâches annulées sont rendues (barrées à l'écran)."""
    emp = employe_courant()
    if not emp:
        return []
    debut, fin = getdate(debut), getdate(fin)
    if fin < debut:
        debut, fin = fin, debut
    fin = min(fin, add_days(debut, 62))
    from customization_app import renfort
    en_renfort = renfort.taches_en_renfort(emp.name, str(debut) + " 00:00:00", str(fin) + " 23:59:59")
    lignes = frappe.get_all(DOCTYPE_TACHE,
                            filters={"docstatus": ["<", 2],
                                     "starts_on": ["between", [str(debut) + " 00:00:00", str(fin) + " 23:59:59"]]},
                            # les siennes, et celles où il est en renfort (08/12/2026)
                            or_filters=[["custom_choix_du_staff", "=", emp.name], ["name", "in", en_renfort or [""]]],
                            fields=["name", "starts_on", "ends_on", "custom_type_dintervention", "custom_client",
                                    "nom_client", "details_adresse", "google_map", "status", "commande_client",
                                    "temps", "raison_annulation"],
                            order_by="starts_on")
    out = []
    for t in lignes:
        jour = str(getdate(t.starts_on))
        if (t.custom_type_dintervention or "") in TYPES_ABSENCE and t.status != "Cancelled":
            # Congé / jour de récupération : un jour grisé dans son agenda, pas une intervention (10/11/2026).
            out.append({"name": t.name, "jour": jour, "ferie": 1, "absence": 1, "type": t.custom_type_dintervention,
                        "client": t.custom_type_dintervention, "debut": "", "fin": "", "status": t.status})
            continue
        out.append({"name": t.name, "jour": jour, "debut": str(t.starts_on)[11:16],
                    "fin": str(t.ends_on)[11:16] if t.ends_on else "", "type": t.custom_type_dintervention or "",
                    "client": t.nom_client or t.custom_client or "", "adresse": (t.details_adresse or "").replace("\n", ", "),
                    "maps": t.google_map or "", "status": t.status, "commande": t.commande_client or "",
                    "duree": t.temps or "", "raison_annulation": t.raison_annulation or ""})
    # Jours fériés et repos hebdomadaires (dimanches) de SA liste, sinon celle de la société — grisés comme
    # dans le calendrier du bureau (demande 10/11/2026).
    try:
        from customization_app.jours_feries import feries, repos_hebdomadaires
        out += [{"name": "FERIE-%s" % j, "jour": str(j), "ferie": 1, "type": _("Jour férié"), "client": nom,
                 "debut": "", "fin": "", "status": "Ferie"} for j, nom in feries(debut, fin, emp.name).items()]
        out += [{"name": "REPOS-%s" % j, "jour": str(j), "ferie": 1, "repos": 1, "type": _("Repos"), "client": nom,
                 "debut": "", "fin": "", "status": "Ferie"} for j, nom in repos_hebdomadaires(debut, fin, emp.name).items()]
    except Exception:
        frappe.log_error(frappe.get_traceback(), "agenda : jours fériés")
    return out


@frappe.whitelist()
def liste():
    """Les sous-traitants et leur situation, pour le panneau d'administration de l'onglet « Sous-traitant »
    (31/10/2026) : tâches ouvertes, stock, solde de caisse, dernière remise, dernière vérification."""
    frappe.only_for(SUPERVISEURS)
    if not _champs_prets():
        return []
    from erpnext.accounts.utils import get_balance_on

    jour = nowdate()
    emps = frappe.get_all("Employee", filters={CHAMP_FLAG: 1},
                          fields=["name", "employee_name", "user_id", "cell_number", "custom_warehouse",
                                  CHAMP_COMPTE, CHAMP_COULEUR, "status"],
                          order_by="status, employee_name")
    for e in emps:
        wh, compte = e.get("custom_warehouse"), e.get(CHAMP_COMPTE)
        e["couleur"] = e.get(CHAMP_COULEUR) or couleur_par_defaut(e.name)
        e["utilisateur_actif"] = cint(frappe.db.get_value("User", e.user_id, "enabled")) if e.user_id else 0
        e["taches_ouvertes"] = frappe.db.count(DOCTYPE_TACHE, {"custom_choix_du_staff": e.name, "status": "Open"})
        e["taches_jour"] = frappe.db.count(DOCTYPE_TACHE, {"custom_choix_du_staff": e.name, "status": ["!=", "Cancelled"],
                                                           "starts_on": ["between", [jour + " 00:00:00", jour + " 23:59:59"]]})
        stock = frappe.get_all("Bin", filters={"warehouse": wh, "actual_qty": [">", 0]},
                               fields=["count(name) as articles", "sum(actual_qty) as unites"])[0] if wh else {}
        e["stock_articles"] = cint(stock.get("articles"))
        e["stock_unites"] = flt(stock.get("unites"))
        e["solde_caisse"] = flt(get_balance_on(compte)) if compte and frappe.db.exists("Account", compte) else None
        e["derniere_cloture"] = (frappe.get_all("Cloture Caisse", filters={"caisse": e.employee_name},
                                                fields=["name", "date_cloture", "statut"],
                                                order_by="date_cloture desc", limit=1) or [None])[0]
        e["derniere_verification"] = (frappe.get_all("Verification Stock", filters={"entrepot": wh},
                                                     fields=["name", "date", "statut"],
                                                     order_by="date desc", limit=1) or [None])[0] if wh else None
    return emps


@frappe.whitelist()
def changer_couleur(employe, couleur):
    """Depuis le panneau d'administration : nouvelle couleur de calendrier, appliquée tout de suite à toutes ses
    tâches OUVERTES (la couleur est stockée sur chaque tâche par api.compute_tache_color) — 31/10/2026."""
    frappe.only_for(SUPERVISEURS)
    couleur = (couleur or "").strip().lower()
    if not re.fullmatch(r"#[0-9a-f]{6}", couleur):
        frappe.throw(_("Couleur attendue au format #rrggbb, reçu « {0} »." ).format(couleur))
    emp = frappe.get_doc("Employee", employe)
    if not cint(emp.get(CHAMP_FLAG)):
        frappe.throw(_("{0} n'est pas un sous-traitant.").format(emp.employee_name))
    emp.db_set(CHAMP_COULEUR, couleur)
    frappe.local._couleurs_sous_traitants = {}
    frappe.db.sql("""UPDATE `tabTache de travail` SET color = %s
                     WHERE custom_choix_du_staff = %s AND status = 'Open' AND docstatus < 2""", (couleur, employe))
    recolorees = frappe.db.count(DOCTYPE_TACHE, {"custom_choix_du_staff": employe, "status": "Open", "color": couleur})
    frappe.db.commit()
    return {"employe": employe, "couleur": couleur, "taches_recolorees": recolorees}


@frappe.whitelist()
def activer(employe, actif=1):
    """Désactiver (statut Left + utilisateur désactivé) ou réactiver un sous-traitant, depuis le panneau."""
    frappe.only_for(SUPERVISEURS)
    emp = frappe.get_doc("Employee", employe)
    if not cint(emp.get(CHAMP_FLAG)):
        frappe.throw(_("{0} n'est pas un sous-traitant.").format(emp.employee_name))
    actif = cint(actif)
    emp.status = "Active" if actif else "Left"
    emp.relieving_date = None if actif else nowdate()
    emp.flags.ignore_permissions = True
    emp.save()
    if emp.user_id and frappe.db.exists("User", emp.user_id):
        frappe.db.set_value("User", emp.user_id, "enabled", actif)
        frappe.clear_cache(user=emp.user_id)
    frappe.db.commit()
    return {"employe": emp.name, "status": emp.status, "utilisateur_actif": actif}
