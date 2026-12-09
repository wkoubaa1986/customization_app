"""Recomptages par dépôt issus d'un contrôle de stock validé."""

from collections import defaultdict

import frappe
from frappe.utils import flt, nowdate

from customization_app import inventaire_magasin as inventaire
from customization_app import zones_magasin as zones


def articles_en_ecart(lignes):
    articles = defaultdict(list)
    for ligne in lignes:
        if not ligne.get("defectueux"):
            articles[ligne["entrepot"], ligne["code"]].append(ligne)
    depots = defaultdict(dict)
    for (entrepot, code), cases in articles.items():
        if flt(sum(c["ecart"] for c in cases), 6):
            depots[entrepot][code] = cases
    return depots


def preparer(controle, feuille):
    """Le contrôle est verrouillé par l'appelant. Reprendre les dépôts en attente après un conflit."""
    suivi = feuille.setdefault("recomptages", {})
    crees = []
    for depot, articles in sorted(articles_en_ecart(feuille["lignes"]).items()):
        if suivi.get(depot, {}).get("inventaire"):
            continue
        frappe.db.get_value("Warehouse", depot, "name", for_update=True)
        conflit = frappe.db.sql("""
            select v.name from `tabInventaire Magasin` v
            join `tabInventaire Magasin Ligne` l on l.parent=v.name
            where v.entrepot=%s and v.statut=%s
              and (l.item_code in %s or (coalesce(v.articles,'')='' and coalesce(v.perimetre,'')=''))
            order by v.name limit 1 for update
        """, (depot, inventaire.EN_COURS, tuple(articles)))
        if conflit:
            suivi[depot] = {"attend": conflit[0][0]}
            continue
        fiche = frappe.new_doc(inventaire.INV)
        fiche.update(dict(controle_stock=controle.name, entrepot=depot, date=nowdate(),
                          statut=inventaire.EN_COURS, ouvert_par=frappe.session.user,
                          articles=zones.SEPARATEUR.join(sorted(articles))))
        for code, cases in sorted(articles.items()):
            lieux = [c["zone"] for c in cases if c["zone"] != inventaire.SANS_ZONE]
            fiche.append("lignes", dict(item_code=code, item_name=cases[0]["libelle"],
                        zones=zones.SEPARATEUR.join(lieux), qte_systeme=sum(c["attendu"] for c in cases),
                        taux=cases[0]["taux"]))
        inventaire._recalculer(fiche)
        fiche.insert(ignore_permissions=True)
        suivi[depot] = {"inventaire": fiche.name}
        crees.append(fiche.name)
    return crees


def variations(*, controle=None, employee=None, debut=None, fin=None, ancien_auteur=None, depots=None):
    """Regrouper d'abord les écritures d'une même pièce par article (lots, séries)."""
    if controle:
        filtre = "v.controle_stock=%(controle)s"
    else:
        attribution = ("coalesce(v.controle_stock,'')='' and v.termine_par=%(ancien_auteur)s"
                       if ancien_auteur else "c.employee=%(employee)s")
        filtre = f"{attribution} and s.posting_date between %(debut)s and %(fin)s"
        if depots:
            filtre += " and v.entrepot in %(depots)s"
    rows = frappe.db.sql(f"""
        select x.inventaire, sum(greatest(x.delta,0)) hausse, -sum(least(x.delta,0)) baisse
        from (
            select v.name inventaire, s.voucher_type, s.voucher_no, s.item_code,
                   sum(s.stock_value_difference) delta
            from `tabInventaire Magasin` v
            left join `tabControle Stock Mensuel` c on c.name=v.controle_stock
            join `tabStock Ledger Entry` s on s.warehouse=v.entrepot and s.is_cancelled=0
                and ((s.voucher_type='Stock Reconciliation' and s.voucher_no=v.rapprochement)
                 or (s.voucher_type='Stock Entry' and s.voucher_no in (v.sortie_stock,v.entree_stock)))
            where v.statut='Terminé' and {filtre}
            group by v.name, s.voucher_type, s.voucher_no, s.item_code
        ) x group by x.inventaire
    """, dict(controle=controle, employee=employee, debut=debut, fin=fin,
              ancien_auteur=ancien_auteur, depots=depots), as_dict=True)
    return {r.inventaire: {"hausse": flt(r.hausse, 3), "baisse": flt(r.baisse, 3),
                           "net": flt(r.hausse - r.baisse, 3)} for r in rows}


def estimation_annuelle(employee, auteur, debut, fin, depots, recomptages):
    """Les anciens inventaires sont attribués au clôturant, les nouveaux au compteur désigné."""
    historiques = variations(ancien_auteur=auteur, debut=debut, fin=fin, depots=depots) if auteur else {}
    valeurs = {**historiques, **recomptages}.values()
    hausse = flt(sum(v["hausse"] for v in valeurs), 3)
    baisse = flt(sum(v["baisse"] for v in valeurs), 3)
    net = flt(hausse - baisse, 3)
    clotures = frappe.db.sql("""
        select count(*) from `tabInventaire Magasin` v
        left join `tabControle Stock Mensuel` c on c.name=v.controle_stock
        where v.statut='Terminé' and v.entrepot in %s and v.termine_le>=%s
          and v.termine_le<date_add(%s, interval 1 day)
          and (c.employee=%s or (coalesce(v.controle_stock,'')='' and v.termine_par=%s))
    """, (depots, debut, fin, employee, auteur))[0][0]
    connu = bool(clotures or historiques or recomptages)
    bilan = dict(hausse=hausse, baisse=baisse, comptabilise=net, provisoire=0.0, estime=net if connu else None,
                 clotures=clotures, exercice_en_cours=fin == nowdate(),
                 articles_recomptes=0, articles_en_attente=0, controles_en_cours=0)
    if fin != nowdate():
        return bilan

    bilan["controles_en_cours"] = frappe.db.count("Controle Stock Mensuel", filters={
        "employee": employee, "mois": ["between", [debut, fin]], "statut": ["in", ["À compter", "À valider"]]})
    lignes = frappe.db.sql("""
        select v.entrepot, l.item_code, l.compte, l.comptes, l.ecart, l.compte_le,
               coalesce(nullif(b.valuation_rate,0),nullif(l.taux_saisi,0),nullif(l.taux,0),
                        nullif(i.valuation_rate,0),i.last_purchase_rate) taux,
               exists(select 1 from `tabStock Ledger Entry` s where s.item_code=l.item_code
                      and s.warehouse=v.entrepot and s.is_cancelled=0 and s.voucher_type='Stock Reconciliation'
                      and s.creation>l.compte_le) corrige_depuis
        from `tabInventaire Magasin` v join `tabControle Stock Mensuel` c on c.name=v.controle_stock
        join `tabInventaire Magasin Ligne` l on l.parent=v.name
        join `tabItem` i on i.name=l.item_code
        left join `tabBin` b on b.item_code=l.item_code and b.warehouse=v.entrepot
        where v.statut='En cours' and v.date<=%s and c.statut='Validé' and c.employee=%s and v.entrepot in %s
    """, (fin, employee, depots), as_dict=True)
    lieux = {}
    for ligne in lignes:
        if ligne.entrepot not in lieux:
            esp = "Hall" if ligne.entrepot == depots[1] else inventaire.espace()
            lieux[ligne.entrepot] = inventaire._zones_par_article(esp)
        attendus = lieux[ligne.entrepot].get(ligne.item_code) or [inventaire.SANS_ZONE]
        if (not ligne.compte or ligne.corrige_depuis or set(attendus) != set(inventaire._charger_cases(ligne))
                or (ligne.ecart and flt(ligne.taux) <= 0)):
            bilan["articles_en_attente"] += 1
            continue
        bilan["articles_recomptes"] += 1
        bilan["provisoire"] += flt(ligne.ecart * flt(ligne.taux), 3)
    bilan["provisoire"] = flt(bilan["provisoire"], 3)
    if connu or bilan["articles_recomptes"]:
        bilan["estime"] = flt(net + bilan["provisoire"], 3)
    return bilan


def detail(controle, suivi):
    valeurs = variations(controle=controle) if suivi else {}
    resultat = []
    for depot, ref in suivi.items():
        ligne = dict(entrepot=depot, **ref)
        if ref.get("inventaire"):
            fiche = frappe.db.get_value(inventaire.INV, ref["inventaire"],
                        ["statut", "rapprochement", "sortie_stock", "entree_stock"], as_dict=True)
            if fiche:
                ligne.update(statut=fiche.statut, ecritures=inventaire._ecritures(fiche),
                             variation=valeurs.get(ref["inventaire"]))
        resultat.append(ligne)
    return resultat
