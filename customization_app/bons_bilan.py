"""Bilan des bons de réduction (04/12/2026) — page /app/bilan-bons.

Trois lectures :
  - l'ESSAI du 3e SMS de relance (relance_bon) : par segment (premier entretien / déjà client), le groupe « Avec bon »
    à côté du groupe « Sans bon » — clients rappelés, venus dans les 30 jours, marge ; et un verdict en une phrase ;
  - les bons PAR MOTIF : offerts, en cours, utilisés, expirés, remise accordée ;
  - les bons offerts à la main PAR PERSONNE (les bons automatiques — 3e SMS, fidélité — n'y sont pas).

« Venu » = un bon de livraison validé portant une main d'œuvre d'entretien (M-E-…) dans les 30 jours après le SMS :
les ventes se lisent sur les bons de livraison. La marge est celle de ce bon de livraison (montant HT − coût des
articles sortis) : la réduction du bon y est déjà, puisqu'elle baisse la main d'œuvre de la commande.
"""
from __future__ import annotations

import math

import frappe
from frappe.utils import add_days, cint, flt, getdate, nowdate

from customization_app import bons_reduction as B
from customization_app import relance_bon as RB

JOURS_SUIVI = 30
MIN_PAR_GROUPE = 30                 # en dessous, aucun verdict : le hasard seul fait des écarts plus grands
ORIGINE_AUTO = "3e SMS automatique"
ORIGINE_FIDELITE = "Fidélité automatique"   # = bon_fidelite.ORIGINE
ORIGINE_SITE = "Offre du site automatique"  # = offre_site.ORIGINE
ORIGINE_CAMPAGNE = "Campagne jamais commandé"   # = offre_site.ORIGINE_CAMPAGNE
ORIGINE_SUITE = "Code filtres après rappel"     # = suite_filtres.ORIGINE
ORIGINE_REVEIL = "SMS de réveil"                # = sms_reveil.ORIGINE_REMISE
ORIGINES = (ORIGINE_AUTO, ORIGINE_FIDELITE, ORIGINE_SITE, ORIGINE_CAMPAGNE, ORIGINE_SUITE, ORIGINE_REVEIL)


# ── Fonctions pures ──────────────────────────────────────────────────────────

def taux(k, n) -> float:
    return round(100.0 * k / n, 1) if n else 0.0


def ecart_net(n1, k1, n2, k2) -> bool:
    """Les deux taux diffèrent-ils plus que le hasard (test des deux proportions, 95 %) ? PURE."""
    if not n1 or not n2:
        return False
    p = (k1 + k2) / float(n1 + n2)
    if p <= 0 or p >= 1:
        return False
    z = (k1 / float(n1) - k2 / float(n2)) / math.sqrt(p * (1 - p) * (1.0 / n1 + 1.0 / n2))
    return abs(z) >= 1.96


def verdict(avec: dict, sans: dict) -> dict:
    """{ton: attente | bon | mauvais | neutre, phrase} pour un segment. PURE.
    avec / sans : {suivis (clients rappelés depuis 30 jours ou plus), venus, marge (DT, sur ces clients)}."""
    n1, n2 = cint(avec.get("suivis")), cint(sans.get("suivis"))
    if min(n1, n2) < MIN_PAR_GROUPE:
        return {"ton": "attente", "phrase": "Trop tôt pour conclure : %d et %d clients suivis pendant 30 jours, il en faut "
                                            "au moins %d par groupe." % (n1, n2, MIN_PAR_GROUPE)}
    k1, k2 = cint(avec.get("venus")), cint(sans.get("venus"))
    m1, m2 = flt(avec.get("marge")) / n1, flt(sans.get("marge")) / n2
    chiffres = "%s %% viennent avec le bon, %s %% sans ; marge par client rappelé : %s DT avec, %s DT sans." % (
        _fr(taux(k1, n1)), _fr(taux(k2, n2)), _fr(round(m1, 1)), _fr(round(m2, 1)))
    if not ecart_net(n1, k1, n2, k2):
        return {"ton": "neutre", "phrase": "Pas de différence prouvée pour l’instant. " + chiffres}
    if k1 / float(n1) <= k2 / float(n2):
        return {"ton": "mauvais", "phrase": "Le bon ne fait pas venir plus de clients. " + chiffres}
    if m1 > m2:
        return {"ton": "bon", "phrase": "Le bon rapporte. " + chiffres}
    return {"ton": "mauvais", "phrase": "Le bon fait venir plus de clients, mais il coûte plus qu’il ne rapporte. " + chiffres}


def _fr(v) -> str:
    return ("%s" % v).replace(".", ",")


def resumer_essai(lignes: list, today) -> list:
    """Par segment : les deux groupes et le verdict. PURE.
    `lignes` : [{segment, groupe, envoye_le, venu_le (ou None), marge, remise}]."""
    today = getdate(today)
    out = []
    for segment in RB.SEGMENTS:
        groupes = {}
        for g in (RB.AVEC, RB.SANS):
            L = [l for l in lignes if l["segment"] == segment and l["groupe"] == g]
            suivis = [l for l in L if add_days(getdate(l["envoye_le"]), JOURS_SUIVI) <= today]
            venus = [l for l in suivis if l.get("venu_le")]
            groupes[g] = {"rappeles": len(L), "suivis": len(suivis), "venus": len(venus), "taux": taux(len(venus), len(suivis)),
                          "deja_venus": sum(1 for l in L if l.get("venu_le")),
                          "marge": round(sum(flt(l.get("marge")) for l in venus), 3),
                          "remise": round(sum(flt(l.get("remise")) for l in venus), 3),
                          "marge_par_client": round(sum(flt(l.get("marge")) for l in venus) / len(suivis), 1) if suivis else 0.0}
        # « Déjà client » ne reçoit plus de bon (06/12/2026) : rien à comparer, on suit seulement combien viennent
        sans_essai = segment not in RB.SEGMENTS_AVEC_BON and not groupes[RB.AVEC]["rappeles"]
        out.append({"segment": segment, "avec": groupes[RB.AVEC], "sans": groupes[RB.SANS], "sans_essai": sans_essai,
                    "verdict": {"ton": "neutre", "phrase": "Rappel sans bon pour tout ce groupe : rien à comparer, on suit "
                                                           "seulement combien viennent."} if sans_essai
                    else verdict(groupes[RB.AVEC], groupes[RB.SANS])})
    return out


def resumer_bons(bons: list, today) -> tuple[list, list]:
    """(par motif, par personne). PURE. `bons` : [{motif, statut, montant_applique, valable_jusquau, offert_par, auto,
    origine}] — `origine` (ou `auto` pour le 3e SMS) : le bon est parti tout seul, il a sa ligne et aucune personne."""
    today = getdate(today)

    def ligne(titre):
        return {"titre": titre, "offerts": 0, "en_cours": 0, "utilises": 0, "expires": 0, "annules": 0, "remise": 0.0}

    def compter(l, b):
        l["offerts"] += 1
        if b["statut"] == B.UTILISE:
            l["utilises"] += 1
            l["remise"] = round(l["remise"] + flt(b.get("montant_applique")), 3)
        elif b["statut"] == B.ANNULE:
            l["annules"] += 1
        elif b["statut"] == B.EXPIRE or (b.get("valable_jusquau") and getdate(b["valable_jusquau"]) < today):
            l["expires"] += 1
        else:
            l["en_cours"] += 1

    motifs, personnes = {}, {}
    for b in bons:
        origine = b.get("origine") or (ORIGINE_AUTO if b.get("auto") else None)
        compter(motifs.setdefault(origine or b["motif"], ligne(origine or b["motif"])), b)
        if not origine:
            compter(personnes.setdefault(b.get("offert_par") or "—", ligne(b.get("offert_par") or "—")), b)
    for l in list(motifs.values()) + list(personnes.values()):
        l["taux"] = taux(l["utilises"], l["utilises"] + l["expires"])
    tri = lambda d: sorted(d.values(), key=lambda l: (-l["offerts"], l["titre"]))
    return tri(motifs), tri(personnes)


# ── Lecture ──────────────────────────────────────────────────────────────────

def _lignes_essai() -> list:
    lignes = frappe.get_all(RB.DOCTYPE, fields=["name", "client", "segment", "groupe", "envoye_le", "bon"], limit_page_length=0)
    if not lignes:
        return []
    clients = list({l.client for l in lignes})
    # Les bons de livraison d'entretien de ces clients, avec leur marge.
    bl = frappe.db.sql(
        """SELECT dn.customer, dn.name, dn.posting_date,
                  SUM(i.base_net_amount) - SUM(IFNULL(i.incoming_rate, 0) * i.stock_qty) AS marge
           FROM `tabDelivery Note` dn JOIN `tabDelivery Note Item` i ON i.parent = dn.name
           WHERE dn.docstatus = 1 AND dn.is_return = 0 AND dn.customer IN %s
             AND dn.name IN (SELECT parent FROM `tabDelivery Note Item` WHERE item_code LIKE %s)
           GROUP BY dn.name ORDER BY dn.posting_date""", (tuple(clients), B.PREFIXE_MO + "%"), as_dict=True)
    par_client = {}
    for b in bl:
        par_client.setdefault(b.customer, []).append(b)
    remises = dict(frappe.get_all(B.DOCTYPE, filters={"name": ["in", [l.bon for l in lignes if l.bon] or [""]]},
                                  fields=["name", "montant_applique"], as_list=True))
    out = []
    for l in lignes:
        fin = add_days(getdate(l.envoye_le), JOURS_SUIVI)
        venu = next((b for b in par_client.get(l.client, []) if getdate(l.envoye_le) <= getdate(b.posting_date) <= fin), None)
        out.append({"segment": l.segment, "groupe": l.groupe, "envoye_le": l.envoye_le,
                    "venu_le": venu.posting_date if venu else None, "marge": flt(venu.marge) if venu else 0.0,
                    "remise": flt(remises.get(l.bon)) if (venu and l.bon) else 0.0})
    return out


def _bons() -> list:
    noms = dict(frappe.get_all("User", fields=["name", "full_name"], as_list=True))
    return [{"motif": b.motif, "statut": b.statut, "montant_applique": b.montant_applique, "valable_jusquau": b.valable_jusquau,
             "offert_par": noms.get(b.offert_par) or b.offert_par, "auto": b.liste_appel == ORIGINE_AUTO,
             "origine": b.liste_appel if b.liste_appel in ORIGINES else None}
            for b in frappe.get_all(B.DOCTYPE, fields=["motif", "statut", "montant_applique", "valable_jusquau", "offert_par",
                                                       "liste_appel"], limit_page_length=0)]


@frappe.whitelist()
def bilan():
    frappe.only_for(("System Manager", "Relances"))
    today = nowdate()
    from customization_app import offre_site as OS

    cfg = B.reglages()
    motifs, personnes = resumer_bons(_bons(), today)
    return {"essai": resumer_essai(_lignes_essai(), today), "motifs": motifs, "personnes": personnes,
            "attente": B.pas_commence(cfg, today),
            # le jour de départ des envois automatiques, que la direction change depuis la page (07/12/2026)
            "debut": str(cfg.get("date_debut") or ""), "peut_regler": "System Manager" in frappe.get_roles(),
            "fidelite": {"actif": bool(cint(cfg.get("fidelite_actif"))), "montant": flt(cfg.get("fidelite_montant")),
                         "mois": cint(cfg.get("fidelite_a_temps_mois")) or 7,
                         "plein_tarif": bool(cint(cfg.get("fidelite_plein_tarif"))),
                         "grand": bool(cint(cfg.get("fidelite_grand_entretien"))),
                         "complet": bool(cint(cfg.get("complet_fidelite"))),
                         "zone": [g.strip() for g in str(cfg.get("zone_gouvernorats") or "").split("\n") if g.strip()]},
            "offre_site": {"actif": bool(cint(cfg.get("offre_site_actif"))), "pourcent": flt(cfg.get("offre_site_pourcent")),
                           "jours": cint(cfg.get("offre_site_validite_jours")) or 30,
                           "max_par_jour": cint(cfg.get("offre_site_max_par_jour")),
                           "panier_max": flt(cfg.get("offre_site_panier_max")),
                           # sa date à elle, qu'il change lui-même (06/12/2026)
                           "debut": str(cfg.get("offre_site_date_debut") or cfg.get("date_debut") or ""),
                           "attente": OS.pas_commencee(cfg, today),
                           "peut_regler": "System Manager" in frappe.get_roles(),
                           "fait_seul": bool(cint(cfg.get("offre_site_fait_seul")) and cint(cfg.get("seul_actif")))},
            # les clients « Hors service » (hors_service, 06/12/2026) : code filtres ou un SMS de remise en service
            "hors": {"actif": bool(cint(cfg.get("hors_actif"))), "filtres": bool(cint(cfg.get("hors_filtres"))),
                     "remise": bool(cint(cfg.get("hors_remise"))), "max_par_jour": cint(cfg.get("hors_max_par_jour")),
                     "mois": cint(cfg.get("hors_redite_mois")) or 12,
                     # chaque envoi a son jour de départ : les codes celui de l'offre du site, la remise le jour général
                     "attente": {"filtres": OS.pas_commencee(cfg, today), "remise": B.pas_commence(cfg, today)}},
            # le rythme des SMS (06/12/2026) : code filtres après un rappel sans réponse, réveil avec remise en service
            "suite": {"actif": bool(cint(cfg.get("suite_actif"))), "delai": cint(cfg.get("suite_delai_jours")) or 30,
                      "age_max": cint(cfg.get("suite_age_max_jours")) or 60, "max_par_jour": cint(cfg.get("suite_max_par_jour")),
                      "mois": cint(cfg.get("suite_redite_mois")) or 12, "reveil_remise": bool(cint(cfg.get("reveil_remise")))},
            # la remise en service du 3e SMS (06/12/2026) : ce qu'on offre à ceux qui ne font pas d'entretien
            "retour": dict(RB.offre(cfg), mois=cint(cfg.get("retour_mois")) or 12, une_fois=bool(cint(cfg.get("retour_une_fois")))),
            "jours_suivi": JOURS_SUIVI, "min_par_groupe": MIN_PAR_GROUPE,
            "reglage": {"actif": bool(cint(cfg.get("sms3_actif"))), "part_bon": flt(cfg.get("sms3_part_bon")),
                        "delai": cint(cfg.get("sms3_delai_jours")), "max_par_jour": cint(cfg.get("sms3_max_par_jour")),
                        "montant": flt(cfg.get("montant_appel")), "validite": cint(cfg.get("validite_appel_jours"))}}
