"""Balises des messages groupés (SMS et e-mail) : les valeurs propres à chaque client, et les articles.

Demande du propriétaire (11/12/2026), devant la fenêtre « Écrire aux clients cochés » : « est-ce que tu peux donner
des valeurs paramétrables par rapport à des valeurs qu'on veut ou des articles ».

Une seule liste, lue par les trois chemins d'envoi : la fenêtre d'Activité clients (`envoi_groupe_b2b`),
l'assistant « Campagne SMS » (`campagne_sms`) et l'ancien bouton « Envoyer SMS » de la campagne.

- Valeurs du client : `{{ nom_client }}`, `{{ commercial }}`, `{{ dernier_achat }}`, `{{ ca_annee }}`,
  `{{ ristourne_acc }}`, `{{ ristourne_uti }}`, `{{ taux_ristourne }}`, `{{ manque_palier }}`, `{{ taux_suivant }}`…
- Articles : `{{ article("CODE") }}` (son nom), `{{ prix("CODE") }}` (le prix TTC de la liste de prix DU CLIENT, le
  même que sur sa fiche client), `{{ prix_public("CODE") }}` (liste « Vente standard »), `{{ remise("CODE") }}`
  (sa remise sur le prix public, en %), `{{ remises_quantite("CODE") }}` (« -5 % dès 3, -10 % dès 8 » : les
  remises par quantité de SA liste de prix, donc de son groupe — les mêmes règles que sa fiche client),
  `{{ prix_quantite("CODE", 10) }}` (son prix à la pièce pour 10, remise par quantité déduite).

RÈGLE : un message ne part jamais avec un trou. Si une balise du message n'a pas de valeur pour un client (pas de
commercial, jamais acheté, pas de palier suivant, pas de prix dans sa liste…), CE client ne reçoit rien et il est
compté à part, avec la raison (`ValeurAbsente`). Une balise inconnue (faute de frappe) arrête tout.

Les anciennes balises gardent leur comportement : `ristourne_acc` et `ristourne_uti` valent 0 quand il n'y a rien,
un secteur inconnu reste vide.
`noms_utilises`, `montant`, `taux`, `jour` et `valeurs_ligne` sont PURES (tests sans base).
"""
import frappe
from frappe import _

# (nom, libellé de la pastille). L'ordre est celui de l'écran.
BALISES = (
    ("nom_client", "Nom du client"),
    ("commercial", "Son commercial"),
    ("dernier_achat", "Date du dernier achat"),
    ("ca_annee", "Achats de l’année (HT)"),
    ("ristourne_acc", "Ristourne acquise"),
    ("ristourne_uti", "Ristourne utilisable"),
    ("taux_ristourne", "Taux de ristourne atteint"),
    ("manque_palier", "Achats manquants pour le palier suivant"),
    ("taux_suivant", "Taux du palier suivant"),
    ("group_client", "Groupe du client"),
    ("secteur", "Secteur"),
)
FONCTIONS = (
    ("article", "Nom de l’article"),
    ("prix", "Prix du client (TTC)"),
    ("prix_public", "Prix public (TTC)"),
    ("remise", "Remise du client sur le prix public (%)"),
    ("remises_quantite", "Remises par quantité de sa liste de prix"),
    ("prix_quantite", "Prix du client à partir d’une quantité"),
)
# Ce que la fenêtre « Insérer un article » propose d'écrire : (libellé, modèle, demande une quantité).
# __CODE__ et __QTE__ sont remplacés à l'écran par l'article et la quantité choisis.
FORMES_ARTICLE = (
    ("Nom et prix du client", "{{ article(__CODE__) }} à {{ prix(__CODE__) }} DT", 0),
    ("Nom, prix du client et prix public", "{{ article(__CODE__) }} à {{ prix(__CODE__) }} DT au lieu de {{ prix_public(__CODE__) }} DT", 0),
    ("Nom, prix du client et remises par quantité", "{{ article(__CODE__) }} à {{ prix(__CODE__) }} DT, {{ remises_quantite(__CODE__) }}", 0),
    ("Nom et prix à partir d’une quantité", "{{ article(__CODE__) }} à {{ prix_quantite(__CODE__, __QTE__) }} DT pièce dès __QTE__", 1),
    ("Remises par quantité seules", "{{ remises_quantite(__CODE__) }}", 0),
    ("Remise du client sur le prix public", "{{ remise(__CODE__) }} %", 0),
    ("Nom seul", "{{ article(__CODE__) }}", 0),
    ("Prix du client seul", "{{ prix(__CODE__) }}", 0),
)
LIBELLES = dict(BALISES)
# Lues dans la ligne « Activité clients » du client (clients_b2b), quand il est B2B.
DE_LA_LIGNE = ("commercial", "dernier_achat", "ca_annee", "taux_ristourne", "manque_palier", "taux_suivant")
LISTE_PUBLIQUE = "Vente standard"


class ValeurAbsente(frappe.ValidationError):
    """Une balise du message n'a pas de valeur pour ce client : il ne reçoit pas le message."""


# ── Règles pures ─────────────────────────────────────────────────────────────

def noms_utilises(message: str) -> set:
    """Les noms (balises et fonctions) qu'un message appelle. Message illisible : ensemble vide, le rendu dira
    l'erreur. PURE."""
    import jinja2
    from jinja2 import meta

    try:
        return set(meta.find_undeclared_variables(jinja2.Environment().parse(message or "")))
    except Exception:
        return set()


def montant(v) -> str | None:
    """1234.5 → « 1 234,500 » ; 521 → « 521 ». Pas de symbole : on écrit « DT » dans le message. PURE."""
    if v is None:
        return None
    v = round(float(v), 3)
    texte = "{:,}".format(int(round(v))) if abs(v - round(v)) < 0.0005 else "{:,.3f}".format(v)
    return texte.replace(",", " ").replace(".", ",")


def taux(v) -> str | None:
    """5.0 → « 5 » ; 7.5 → « 7,5 ». Sans « % » : on l'écrit dans le message. PURE."""
    if v is None:
        return None
    return ("%.2f" % float(v)).rstrip("0").rstrip(".").replace(".", ",")


def jour(v) -> str | None:
    """« 2026-06-27 » → « 27/06/2026 ». PURE."""
    texte = str(v or "")[:10]
    if len(texte) != 10:
        return None
    return "%s/%s/%s" % (texte[8:10], texte[5:7], texte[0:4])


def texte_remises(paliers: list | None, prix=100) -> str | None:
    """Un seuil par quantité, seulement quand il fait gagner plus que le précédent."""
    from customization_app.marge_minimale import prix_palier

    par_seuil = {}
    for p in paliers or []:
        seuil = float(p.get("min_qty") or 1)
        essai = prix_palier(prix, p)
        if seuil not in par_seuil or essai < par_seuil[seuil][0]:
            par_seuil[seuil] = (essai, p)
    morceaux, meilleur = [], prix or 0
    for seuil, (essai, p) in sorted(par_seuil.items()):
        if essai >= meilleur:
            continue
        meilleur = essai
        if p.get("montant"):
            texte = "-%s DT" % montant(p["montant"])
        elif p.get("fixe"):
            texte = "%s DT" % montant(p["fixe"])
        else:
            texte = "-%s %%" % taux(p["pct"])
        morceaux.append("%s dès %s" % (texte, taux(seuil)))
    return ", ".join(morceaux) or None


def prix_pour(prix, paliers, quantite):
    """Le même palier que la liste du client, même si le seuil suivant est masqué."""
    from booking_ristourne.catalogue_client import _palier_pour
    from customization_app.marge_minimale import prix_palier

    atteint, _ = _palier_pour(paliers, quantite, prix=prix)
    return round(prix_palier(prix, atteint or {}), 3)


def remise_pour(paliers: list | None, qte) -> float:
    """La remise (en %) atteinte pour cette quantité : la meilleure des règles dont le seuil est atteint et le
    plafond (max_qty) non dépassé. 0 s'il n'y en a pas. PURE."""
    qte = float(qte or 0)
    return max((float(p.get("pct") or 0) for p in paliers or []
                if float(p.get("min_qty") or 1) <= qte and (not p.get("max_qty") or qte <= float(p["max_qty"]))),
               default=0.0)


def remise_sur_public(prix_client, prix_public) -> float | None:
    """La remise du client sur le prix public, en %, arrondie au dixième ; None s'il n'y en a pas. PURE."""
    if not prix_client or not prix_public or float(prix_public) <= 0:
        return None
    r = round((float(prix_public) - float(prix_client)) / float(prix_public) * 100, 1)
    return r if r > 0 else None


def valeurs_ligne(ligne: dict | None) -> dict:
    """Les balises lues dans la ligne « Activité clients » d'un client B2B. None = pas de valeur. PURE."""
    ligne = ligne or {}
    palier = ((ligne.get("ristourne") or {}).get("palier")) or None
    prochain = (palier or {}).get("prochain") or None
    return {
        "commercial": (ligne.get("commercial") or "").strip() or None,
        "dernier_achat": jour(ligne.get("derniere_bl")),
        "ca_annee": montant(ligne.get("ca_ht_annee")) if ligne else None,
        "taux_ristourne": taux(palier.get("taux")) if palier else None,
        "manque_palier": montant(prochain.get("manque")) if prochain and float(prochain.get("manque") or 0) > 0 else None,
        "taux_suivant": taux(prochain.get("taux")) if prochain else None,
    }


# ── Lecture (mise en mémoire le temps de la requête ou de la tâche d'envoi) ──

def _memoire(cle: str) -> dict:
    tout = getattr(frappe.local, "_balises_message", None)
    if tout is None:
        tout = frappe.local._balises_message = {}
    return tout.setdefault(cle, {})


def _ligne_b2b(client: str) -> dict | None:
    m = _memoire("lignes")
    if "toutes" not in m:
        from customization_app import clients_b2b as CB

        m["toutes"] = {l["client"]: l for l in CB._charger(list(CB.GROUPES_B2B))["lignes"]}
    return m["toutes"].get(client)


def _hors_b2b(client: str) -> dict:
    """Commercial et dernier achat d'un client qui n'est pas dans Activité clients ; pas de palier pour lui."""
    commercial = frappe.db.get_value("Sales Team", {"parenttype": "Customer", "parent": client}, "sales_person",
                                     order_by="idx")
    dernier = frappe.db.sql("""select max(posting_date) from `tabDelivery Note`
                               where customer = %s and docstatus = 1 and is_return = 0""", client)[0][0]
    return valeurs_ligne({"commercial": commercial, "derniere_bl": dernier})


def _de_la_ligne(client: str) -> dict:
    m = _memoire("valeurs")
    if client not in m:
        ligne = _ligne_b2b(client)
        m[client] = valeurs_ligne(ligne) if ligne else _hors_b2b(client)
    return m[client]


def _nom_article(code: str) -> str:
    m = _memoire("articles")
    if code not in m:
        m[code] = frappe.db.get_value("Item", code, "item_name")
    if not m[code]:
        frappe.throw(_("Article inconnu dans le message : {0}").format(code))
    return m[code]


def _fiche_tarif(code, liste):
    from booking_ristourne.catalogue_client import _lignes_liste

    m = _memoire("fiches_tarif")
    if (liste, code) not in m:
        fiches = _lignes_liste([code], liste)
        m[liste, code] = fiches[0] if fiches else {}
    return m[liste, code]


def _prix_liste(code: str, liste: str) -> float | None:
    return _fiche_tarif(code, liste).get("prix_ttc")


def _liste_du_client(client: str) -> str:
    from booking_ristourne.catalogue_client import liste_de_prix_du_client

    m = _memoire("listes")
    if client not in m:
        m[client] = liste_de_prix_du_client(client) if client else LISTE_PUBLIQUE
    return m[client]


def _paliers(code: str, liste: str) -> list:
    return _fiche_tarif(code, liste).get("remises_quantite") or []


def _fonctions(client: str) -> dict:
    def article(code):
        return _nom_article(str(code))

    def prix(code):
        code, liste = str(code), _liste_du_client(client)
        _nom_article(code)
        p = _prix_liste(code, liste)
        if not p:
            raise ValeurAbsente(_("pas de prix pour {0} dans sa liste « {1} »").format(code, liste))
        return montant(p)

    def prix_public(code):
        code = str(code)
        _nom_article(code)
        p = _prix_liste(code, LISTE_PUBLIQUE)
        if not p:
            frappe.throw(_("Pas de prix public pour l'article {0}.").format(code))
        return montant(p)

    def remise(code):
        code, liste = str(code), _liste_du_client(client)
        _nom_article(code)
        r = remise_sur_public(_prix_liste(code, liste), _prix_liste(code, LISTE_PUBLIQUE))
        if r is None:
            raise ValeurAbsente(_("pas de remise sur {0} dans sa liste « {1} »").format(code, liste))
        return taux(r)

    def remises_quantite(code):
        code, liste = str(code), _liste_du_client(client)
        _nom_article(code)
        texte = texte_remises(_paliers(code, liste), _prix_liste(code, liste))
        if not texte:
            raise ValeurAbsente(_("pas de remise par quantité sur {0} dans sa liste « {1} »").format(code, liste))
        return texte

    def prix_quantite(code, quantite):
        code, liste = str(code), _liste_du_client(client)
        _nom_article(code)
        try:
            quantite = float(quantite)
        except (TypeError, ValueError):
            quantite = 0
        if quantite <= 0:
            frappe.throw(_("Quantité invalide pour le prix de {0}.").format(code))
        p = _prix_liste(code, liste)
        if not p:
            raise ValeurAbsente(_("pas de prix pour {0} dans sa liste « {1} »").format(code, liste))
        return montant(prix_pour(p, _paliers(code, liste), quantite))

    return {"article": article, "prix": prix, "prix_public": prix_public, "remise": remise,
            "remises_quantite": remises_quantite, "prix_quantite": prix_quantite}


def contexte(client: str, nom: str, groupe: str, secteur: str = "", message: str | None = None,
             sans_ristourne: bool = False) -> dict:
    """Les valeurs du client pour un message. Seules les balises que le message appelle sont calculées.
    `sans_ristourne` : pour vérifier vite un grand nombre de clients, la ristourne (lente, jamais absente) vaut 0."""
    from customization_app.customize_erpnext.doctype.compagne_sms.compagne_sms import get_ristourne_acc, get_ristourne_uti

    voulus = noms_utilises(message) if message is not None else set(LIBELLES) | {f for f, _l in FONCTIONS}
    ctx = {"nom_client": nom or "", "group_client": groupe or "", "secteur": secteur or ""}
    if "secteur" in voulus and not ctx["secteur"] and client:
        from customization_app import campagne_sms

        ctx["secteur"] = campagne_sms._secteurs_clients([client]).get(client) or ""
    for cle, lire in (("ristourne_acc", get_ristourne_acc), ("ristourne_uti", get_ristourne_uti)):
        if cle in voulus:
            # Toujours un nombre (les anciens messages le comparent ou le calculent), arrondi au millime.
            ctx[cle] = 0.0 if sans_ristourne or not client else round(float(lire(client) or 0), 3)
    if client and voulus & set(DE_LA_LIGNE):
        ctx.update(_de_la_ligne(client))
    else:
        ctx.update({k: None for k in DE_LA_LIGNE})
    ctx.update(_fonctions(client))
    return ctx


def rendre(message: str, client: str, nom: str, groupe: str, secteur: str = "", sans_ristourne: bool = False) -> str:
    """Le message de CE client. `ValeurAbsente` : il ne doit rien recevoir (la raison est dans l'erreur).
    Toute autre erreur (balise inconnue, article inconnu, faute de syntaxe) vaut pour tous les clients."""
    import jinja2

    try:
        jinja2.Environment().parse(message or "")
    except jinja2.TemplateSyntaxError as e:
        frappe.throw(_("Balise mal écrite dans le message (ligne {0}) : chaque balise s'ouvre par {{ et se ferme par }}.").format(
            e.lineno or 1))
    voulus = noms_utilises(message)
    ctx = contexte(client, nom, groupe, secteur, message, sans_ristourne=sans_ristourne)
    inconnus = sorted(n for n in voulus if n not in ctx and n not in frappe.get_jenv().globals)
    if inconnus:
        frappe.throw(_("Balise inconnue dans le message : {0}").format(", ".join("{{ %s }}" % n for n in inconnus)))
    # Seules les nouvelles balises écartent un client ; nom, groupe, secteur et ristourne gardent leur ancien rendu.
    absents = [LIBELLES[n] for n in DE_LA_LIGNE if n in voulus and ctx.get(n) is None]
    if absents:
        raise ValeurAbsente(_("pas de valeur pour : {0}").format(", ".join(absents)))
    try:
        return (frappe.render_template(message or "", ctx) or "").strip()
    except ValeurAbsente:
        raise
    except frappe.ValidationError:
        raise
    except Exception as e:
        frappe.throw(_("Balise ou syntaxe invalide dans le message : {0}").format(str(e)[:160]))


def pour_ecran() -> dict:
    """Les pastilles à montrer sous le message."""
    return {"valeurs": [{"balise": "{{ %s }}" % n, "libelle": l} for n, l in BALISES],
            "articles": [{"fonction": n, "libelle": l} for n, l in FONCTIONS],
            "formes": [{"libelle": l, "modele": m, "quantite": q} for l, m, q in FORMES_ARTICLE]}


@frappe.whitelist()
def exemple_article(article: str, quantite=None) -> dict:
    """Pour la fenêtre « Insérer un article » : ce que chaque liste de prix (donc chaque groupe de clients) lira
    pour cet article — prix, remise sur le prix public, remises par quantité, prix pour la quantité demandée."""
    if not frappe.has_permission("Compagne SMS", "create"):
        frappe.throw(_("Réservé à qui peut créer une campagne SMS."), frappe.PermissionError)
    article = (article or "").strip()
    nom = _nom_article(article)
    try:
        quantite = float(quantite or 0)
    except (TypeError, ValueError):
        quantite = 0
    listes = frappe.get_all("Price List", filters={"selling": 1, "enabled": 1}, pluck="name", order_by="name")
    public = _prix_liste(article, LISTE_PUBLIQUE)
    lignes = []
    for liste in sorted(listes, key=lambda x: (x == LISTE_PUBLIQUE, x)):
        p = _prix_liste(article, liste)
        paliers = _paliers(article, liste)
        r = remise_sur_public(p, public) if liste != LISTE_PUBLIQUE else None
        lignes.append({"liste": liste, "prix": montant(p) if p else None, "remise": taux(r) if r else None,
                       "remises_quantite": texte_remises(paliers, p),
                       "prix_quantite": montant(prix_pour(p, paliers, quantite))
                       if p and quantite > 0 else None})
    return {"article": article, "nom": nom, "quantite": quantite or None, "lignes": lignes}
