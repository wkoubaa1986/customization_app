"""Report manuel du 15/12/2026, hors session Articles et hors migration.

    bench --site SITE execute customization_app.report_acide_sel.reporter
    bench --site SITE execute customization_app.report_acide_sel.reporter --kwargs '{"appliquer": 1}'

Exécuter dans une transaction dédiée. Seul l'appelant (bench execute) valide
la transaction. Les verrous de l'aperçu sont libérés à la fin de la commande.
"""
from unittest.mock import patch

import frappe
from frappe.utils import today

from .sessions_articles import plan, projection_unite, publication, unites
from .sessions_articles import conversion_unites as conversion

SEL, SAC, KILO = "S-S25", "A-C-S25", "A-C-1KG"
UNITE_SAC = "Sac-25 Kg"
# Code source, unité constatée avant correction, unité cible, anciennes unités par nouvelle unité.
CIBLES = {
    SEL: (SEL, "Pièce", UNITE_SAC, 1),
    SAC: ("A-C-25kg", "Kg", UNITE_SAC, 1),
    KILO: ("A-C", "100 Gram", "Kg", 10),
}
VENTES = ("Vente standard", "Technicien", "Quincaillerie", "Compte Pro", "Pro Grand Rayon")
ACHAT = "Achat standard"
PRIX = {SAC: {**dict.fromkeys(VENTES, "250"), ACHAT: "135"}, KILO: {ACHAT: "5.4"}}
# Facteurs APRÈS conversion. Une autre combinaison reste sur la fiche pour décision.
RETRAITS = {SAC: {"100 Gram": "1", "Pièce": "1"}, KILO: {"Pièce": "0.1"}}
TEMOIN = "report-acide-sel-20261215"

# Seules les valeurs finales des fiches sont reprises des pièces du travail 61.
# Les lignes, quantités, tarifs de départ et empreintes viennent du site courant.
FICHES = {
    SEL: {
        "item_name": "Sel pour adoucisseur – Sac de 25 kg",
        "description": "Sel régénérant AQUA soft en pastilles pour adoucisseur d’eau, pureté NaCl supérieure "
                       "à 99,4 %, conforme à la norme EN 973A, conditionné en sac de 25 kg.",
    },
    SAC: {
        "item_name": "Acide citrique monohydraté – Sac de 25 kg",
        "description": "Acide citrique monohydraté ENSIGN (E330), en poudre cristalline blanche, "
                       "conditionné en sac de 25 kg.",
    },
    KILO: {
        "item_name": "Acide citrique monohydraté – 1 kg",
        "description": "Acide citrique monohydraté ENSIGN (E330) en poudre cristalline blanche, vendu au kilogramme. "
                       "Une unité correspond à 1 kg net.",
        "purchase_uom": "Kg",
        "sales_uom": "Kg",
        "weight_per_unit": 1,
        "weight_uom": "Kg",
        "custom_seo_weight": 1,
        "custom_generate_seo": 1,
        "custom_seo_title": "Acide citrique monohydraté 1 kg – ENSIGN E330",
        "custom_seo_slug": "acide-citrique-monohydrate-1-kg-ensign-e330",
        "custom_seo_keywords": "acide citrique monohydraté 1 kg, acide citrique E330, acide citrique ENSIGN, "
                               "acide citrique en poudre, acide citrique au kilo Tunisie",
        "custom_seo_meta_description": "Acide citrique monohydraté ENSIGN E330 vendu au kilogramme en Tunisie. "
                                       "Poudre cristalline blanche très soluble dans l’eau. Prix pour 1 kg net.",
        "custom_web_short_description": "Acide citrique monohydraté ENSIGN (E330) en poudre cristalline blanche, "
                                        "très soluble dans l’eau. Vendu au kilogramme. Le prix affiché correspond à 1 kg net.",
        "custom_web_long_description": """<h2>Acide citrique monohydraté ENSIGN (E330) – 1 kg</h2>
<p>Cette poudre cristalline blanche se dissout facilement dans l’eau. L’acide citrique sert à ajuster l’acidité d’une solution et à fixer certains ions métalliques.</p>
<h3>Quantité et prix</h3>
<p>Le prix est indiqué au kilogramme. Une unité correspond à <strong>1 kg net</strong> d’acide citrique. Pour commander 2 kg, sélectionnez 2 unités.</p>
<h3>Caractéristiques</h3>
<ul>
<li>Marque ENSIGN</li>
<li>Forme monohydratée, également appelée <em>Citric Acid Monohydrate</em></li>
<li>Code E330</li>
<li>Numéro CAS 5949-29-1</li>
</ul>
<h3>Conservation</h3>
<p>Refermez soigneusement l’emballage après chaque utilisation et conservez la poudre à l’abri de l’humidité pour limiter la formation de grumeaux.</p>""",
    },
}


def _different(valeur, cible):
    if isinstance(cible, int) and valeur is not None:
        return conversion.number(valeur) != str(cible)
    return valeur != cible


def _tarifs(code, rows, jour):
    """Corriger uniquement le tarif public en vigueur, jamais un tarif client, fournisseur ou de lot."""
    tarifs = {}
    for nom, ligne in rows.items():
        tarifs[nom] = dict(liste=ligne["price_list"], devise=ligne["currency"], uom=ligne["uom"],
                           apres_conversion=ligne["price_list_rate"], apres=ligne["price_list_rate"])
    for liste, prix in PRIX.get(code, {}).items():
        candidats = [nom for nom, r in rows.items() if r["price_list"] == liste
                     and not any(r.get(k) for k in ("customer", "supplier", "batch_no"))
                     and (not r.get("valid_from") or r["valid_from"] <= jour)
                     and (not r.get("valid_upto") or r["valid_upto"] >= jour)]
        if len(candidats) != 1:
            raise ValueError(f"{liste} · {len(candidats)} tarifs généraux en vigueur, un seul attendu.")
        nom, = candidats
        ligne = rows[nom]
        if (ligne["currency"] != "TND" or ligne["uom"] != CIBLES[code][2]
                or not ligne["buying" if liste == ACHAT else "selling"]
                or conversion.decimal(ligne.get("packing_unit") or 0) not in (0, 1)):
            raise ValueError(f"{liste} · vérifier la devise, le sens et l’unité du tarif {nom}.")
        tarifs[nom]["apres"] = prix
    return tarifs


def _unites(rows):
    return {nom: dict(unite=r["uom"], facteur=conversion.number(r["conversion_factor"]))
            for nom, r in rows.items()}


def _catalogue(code, source, etat, changements, jour):
    """Projeter les lignes du moteur sans modifier ni l'instantané ni le lot à appliquer."""
    rows = etat["rows"]
    apres = {dt: dict(rows[dt]) for dt in ("Item", "Item Price", conversion.UOMS)}
    for p in changements:
        dt, nom = p["dt"], p["name"]
        if dt in apres:
            apres[dt][nom] = dict(apres[dt].get(nom, {}), **p["after"])
    fiche = apres["Item"][source]
    manquants = FICHES[code].keys() - fiche.keys()
    if manquants:
        raise ValueError("Champs absents · " + ", ".join(sorted(manquants)))
    champs = {k: dict(avant=rows["Item"][source][k], apres=v)
              for k, v in FICHES[code].items() if _different(fiche[k], v)}
    tarifs = _tarifs(code, apres["Item Price"], jour)
    for nom, tarif in tarifs.items():
        initial = rows["Item Price"][nom]
        tarif.update(avant=initial["price_list_rate"], uom_avant=initial["uom"])
    facteurs = _unites(apres[conversion.UOMS])
    unite = CIBLES[code][2]
    if sum(u == dict(unite=unite, facteur="1") for u in facteurs.values()) != 1:
        raise ValueError("Unité de stock absente ou incohérente dans la table des unités.")
    retirer, verifier = {}, {}
    finale = dict(fiche, **FICHES[code])
    for nom, u in facteurs.items():
        if u["unite"] == unite:
            continue
        if RETRAITS.get(code, {}).get(u["unite"]) == u["facteur"]:
            if (u["unite"] in (finale.get("purchase_uom"), finale.get("sales_uom"))
                    or any(t["uom"] == u["unite"] for t in tarifs.values())):
                raise ValueError(f"{u['unite']} encore utilisée par la fiche ou un tarif après conversion.")
            retirer[nom] = u
        else:
            verifier[nom] = u
    return dict(code_avant=source, code_apres=code, champs=champs, prix=tarifs,
                unites_avant=_unites(rows[conversion.UOMS]), unites_a_retirer=retirer,
                unites_apres={n: u for n, u in facteurs.items() if n not in retirer},
                unites_a_verifier_sans_retrait=verifier)


def _details(changements):
    """Regrouper les changements identiques (notamment les libellés du sel), garder chaque identifiant."""
    groupes = {}
    for p in changements:
        cle = (p["dt"], plan.canonical(p["before"]), plan.canonical(p["after"]))
        groupe = groupes.setdefault(cle, dict(doctype=p["dt"], lignes=[], avant=p["before"], apres=p["after"]))
        groupe["lignes"].append(p["name"])
    return list(groupes.values())


def _preparer():
    # Même ordre de verrouillage pour deux lancements simultanés, y compris les codes encore libres.
    articles = {nom: frappe.db.get_value("Item", nom, "stock_uom", for_update=True)
                for nom in sorted(set(CIBLES) | {c[0] for c in CIBLES.values()})}
    fait = bool(frappe.db.get_value("Comment", TEMOIN, "name", for_update=True))
    bilan = dict(applique=False, deja_applique=fait, articles={}, refus=[], effets=[])
    lot, etats = [], {}
    if fait:
        return bilan, lot
    jour = today()
    for code, (origine, ancienne, cible, facteur) in CIBLES.items():
        try:
            presents = [nom for nom in {origine, code} if articles[nom] is not None]
            if len(presents) != 1:
                raise ValueError(f"{origine} → {code} · ancien et nouveau codes occupés, ou article absent.")
            source, = presents
            if articles[source] == ancienne:
                req = conversion.request(source, cible, facteur, "Report manuel acide et sel du 15/12/2026")
                revue, changements, etat = unites.prepare(req)
                if revue["ancienne_unite"] != ancienne:
                    raise ValueError("L’unité a changé pendant la préparation.")
                lot.append((revue, changements, etat))
            elif articles[source] == cible:
                etat = unites.snapshot(source, cible)
                changements = []
                revue = dict(article=source, ancienne_unite=cible, nouvelle_unite=cible, facteur="1",
                             lignes={}, refus=etat["refus"],
                             alertes=[s for s in etat["alertes"] if s != conversion.WOO_SCALE], stock=[
                                 dict(entrepot=b["warehouse"], avant=b["actual_qty"], apres=b["actual_qty"],
                                      taux_avant=b["valuation_rate"], taux_apres=b["valuation_rate"],
                                      valeur=b["stock_value"]) for b in etat["rows"]["Bin"].values()])
            else:
                raise ValueError(f"Unité inattendue sur {source} · {articles[source]}.")
            etats[code] = etat
            # Les tarifs de la revue intermédiaire ne comprennent pas encore les prix finaux.
            detail = {k: v for k, v in revue.items() if k != "prix"}
            bilan["articles"][code] = dict(conversion=detail)
            if revue["refus"]:
                bilan["refus"].extend(f"{code} · {raison}" for raison in revue["refus"])
                continue
            bilan["articles"][code].update(_catalogue(code, source, etat, changements, jour))
        except ValueError as exc:
            bilan["refus"].append(f"{code} · {exc}")
    if not bilan["refus"]:
        try:
            combines = projection_unite.combined_changes([c for _, c, _ in lot], unites._merged(etats.values()))
            bilan["detail_conversions"] = _details(combines)
        except ValueError as exc:
            bilan["refus"].append(str(exc))
    return bilan, lot


def _prix_a_modifier(article):
    return {nom: p["apres"] for nom, p in article["prix"].items() if p["apres_conversion"] != p["apres"]}


def _enregistrer(article):
    code = article["code_apres"]
    if article["champs"] or article["unites_a_retirer"]:
        doc = frappe.get_doc("Item", code, for_update=True)
        doc.check_permission("write")
        publication._set_values(doc, {k: d["apres"] for k, d in article["champs"].items()})
        for ligne in list(doc.uoms):
            if ligne.name in article["unites_a_retirer"]:
                doc.remove(ligne)
        doc.save()
    for nom, montant in _prix_a_modifier(article).items():
        prix = frappe.get_doc("Item Price", nom, for_update=True)
        prix.check_permission("write")
        publication._set_values(prix, {"price_list_rate": montant})
        prix.save()


def _verifier(article, converti):
    code = article["code_apres"]
    courant = unites.snapshot(code, CIBLES[code][2])
    rows = courant["rows"]
    fiche = rows["Item"][code]
    if fiche["item_code"] != code or any(_different(fiche[k], v) for k, v in FICHES[code].items()):
        raise ValueError(f"{code} · fiche finale différente de l’aperçu.")
    if article["code_avant"] != code and frappe.db.get_value("Item", article["code_avant"], "name", for_update=True):
        raise ValueError(f"{code} · ancien code encore présent.")
    if _unites(rows[conversion.UOMS]) != article["unites_apres"]:
        raise ValueError(f"{code} · table des unités différente de l’aperçu.")
    prix = rows["Item Price"]
    if prix.keys() != article["prix"].keys():
        raise ValueError(f"{code} · lignes de prix ajoutées ou perdues.")
    for nom, p in article["prix"].items():
        r = prix[nom]
        if (r["item_code"], r["price_list"], r["currency"], r["uom"], r["price_list_rate"]) != (
                code, p["liste"], p["devise"], p["uom"], p["apres"]):
            raise ValueError(f"{code} · tarif différent de l’aperçu · {nom}.")
    # snapshot ne charge plus les définitions UOM des lignes enlevées de la fiche.
    retirees = {u["unite"] for u in article["unites_a_retirer"].values()}
    attendu = dict(converti, unites={k: v for k, v in converti["unites"].items() if k not in retirees})
    if projection_unite.movement_fingerprint(attendu) != projection_unite.movement_fingerprint(courant):
        raise ValueError(f"{code} · les mouvements ou le stock ont changé après la conversion.")


def _appliquer(bilan, lot):
    articles = bilan["articles"]
    # Comme en publication, un libellé non vide déclenche horodatage et commentaires sur les parents.
    # apply_batch ne consulte aucune session et vérifie les valeurs relues avant tout renommage.
    nombre, apres = unites.apply_batch("manuelle du 15/12/2026 (acide et sel, hors MCP)", lot)
    par_source = {u["article"]: etat for (u, _, _), etat in zip(lot, apres, strict=True)}
    convertis = {}
    for code, article in articles.items():
        source = article["code_avant"]
        # Une facture commune a pu changer de total même pour un article déjà converti.
        convertis[code] = par_source.get(source) or unites.snapshot(source, CIBLES[code][2])
    renommages = [(a["code_avant"], code) for code, a in articles.items() if a["code_avant"] != code]
    for ancien, nouveau in renommages:
        frappe.rename_doc("Item", ancien, nouveau, merge=False, show_alert=False, rebuild_search=False)
    for article in articles.values():
        _enregistrer(article)
    for code, article in articles.items():
        _verifier(article, convertis[code])
    # Témoin transactionnel, indépendant des sessions. Une relance ne doit pas écraser un tarif ultérieur.
    frappe.get_doc(dict(doctype="Comment", comment_type="Info", reference_doctype="Item", reference_name=KILO,
                        content="Report du 15/12/2026 effectué pour A-C-1KG, A-C-S25 et S-S25.")).insert(set_name=TEMOIN)
    if renommages:
        frappe.enqueue("frappe.utils.global_search.rebuild_for_doctype", doctype="Item", enqueue_after_commit=True)
    bilan.update(applique=True, documents_convertis=nombre)


def reporter(appliquer=0):
    """Aperçu par défaut. Recalcule sous verrou, sans réutiliser un lot préparé ailleurs."""
    if frappe.session.user != "Administrator" and "System Manager" not in frappe.get_roles():
        raise frappe.PermissionError("Report réservé à Administrator ou System Manager.")
    if frappe.conf.get("articles_session_id"):
        raise frappe.PermissionError("Report interdit dans une copie de session Articles.")
    if str(appliquer) not in ("0", "1"):
        raise ValueError("Choisir appliquer=0 ou appliquer=1.")
    try:
        with patch.object(frappe.db, "commit", side_effect=RuntimeError("Commit intermédiaire interdit pendant le report.")):
            bilan, lot = _preparer()
            if bilan["refus"]:
                if str(appliquer) == "1":
                    raise ValueError("Report refusé · " + " / ".join(bilan["refus"]))
                return bilan
            articles = bilan["articles"]
            if not lot and not any(a["code_avant"] != code or a["champs"] or a["unites_a_retirer"]
                                   or _prix_a_modifier(a) for code, a in articles.items()):
                bilan["deja_applique"] = True
                return bilan
            bilan["effets"] = [
                "Les liens ERPNext suivent les renommages. Après commit, after_rename avertit product-search "
                "si le webhook est configuré. Les fiches sauvegardées sont aussi réindexées.",
                "WooCommerce · au prochain passage articles (02 h, le samedi à minuit), vérifier le stock au kilo "
                "et les SKU A-C-S25 et A-C-1KG selon la correspondance configurée entre code article et SKU.",
                "A-C-1KG · la revue active custom_generate_seo. Si la synchronisation est active, son prochain "
                "passage peut appeler l’IA, remplacer les textes repris et traiter les images.",
                "WooCommerce · les tarifs enregistrés après conversion déclenchent après commit la synchronisation du prix public "
                "de la liste configurée. Les prix convertis par le moteur seul passent à la synchronisation de 01 h 45.",
                "Les noms et descriptions sont recopiés sur les tarifs. Les prix de vente enregistrés peuvent "
                "recalculer les ensembles selon la configuration d’Analyse Articles.",
                "Les documents convertis sont horodatés et commentés. Un témoin du report est inscrit sur A-C-1KG.",
            ]
            if str(appliquer) == "1":
                _appliquer(bilan, lot)
            return bilan
    except Exception:
        # Un rollback complet efface également les tâches enregistrées pour après commit.
        frappe.db.rollback()
        raise
