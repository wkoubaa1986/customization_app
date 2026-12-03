"""Sectorisation géographique : gouvernorat -> ville -> secteur.

Depuis le 03/12/2026, la table qui FAIT FOI est celle du réglage « Règles de livraison » (villes : secteur,
intervention, ouverture prévue) — lue par `table()` / `secteur_de()`. Le dictionnaire ci-dessous (généré le 27/08/2026
depuis l'ancien quick entry client) n'est plus que la liste de départ et le secours sans site. La fiche Adresse, le
quick entry client, le portail /rdv et le site WooCommerce lisent tous `table()`.
"""

VILLES_PAR_GOUVERNORAT = {
 "Ariana": {
  "Ariana ville": "Secteur 2",
  "Borj Louzir": "Secteur 2",
  "Borj touil": "Secteur 2",
  "Charguia 1": "Secteur 2",
  "Charguia 2": "Secteur 2",
  "Chotrana 1": "Secteur 2",
  "Chotrana 2": "Secteur 1",
  "Chotrana 3": "Secteur 1",
  "Cité Ennasr 1": "Secteur 2",
  "Cité Ennasr 2": "Secteur 2",
  "Dar Fadhal": "Secteur 1",
  "El Ghazala": "Secteur 2",
  "El Menzah 5": "Secteur 2",
  "El Menzah 6": "Secteur 2",
  "El Menzah 7": "Secteur 2",
  "El Menzah 8": "Secteur 2",
  "Ettadhamen": "Secteur 3",
  "Kalaat El Andalous": "Secteur 8",
  "Mnihla": "Secteur 3",
  "Raoued": "Secteur 1",
  "Riadh Andalous": "Secteur 2",
  "Sidi Thabet": "Secteur 3",
  "Soukra": "Secteur 1"
 },
 "Beja": {
  "Amdoun": "Hors Secteur",
  "Beja": "Hors Secteur",
  "Goubellat": "Hors Secteur",
  "Majaz al Bab": "Hors Secteur",
  "Nefza": "Hors Secteur",
  "Teboursouk": "Hors Secteur",
  "Testour": "Hors Secteur",
  "Thibar": "Hors Secteur"
 },
 "Ben Arous": {
  "Ben Arous": "Secteur 5",
  "Borj Cédria": "Secteur 6",
  "BouMhel el-Bassatine": "Secteur 6",
  "EL M'GHIRA": "Secteur 5",
  "El Mourouj": "Secteur 5",
  "Ezzahra": "Secteur 6",
  "Fouchana": "Secteur 5",
  "Hammam Chott": "Secteur 6",
  "Hammam Lif": "Secteur 6",
  "Medina Jedida": "Secteur 5",
  "Megrine": "Secteur 5",
  "Mohamedia": "Secteur 5",
  "Mornag": "Secteur 5",
  "Naassen": "Secteur 5",
  "Rades": "Secteur 6"
 },
 "Bizerte": {
  "Bizerte": "Secteur 8",
  "Djoumime": "Hors Secteur",
  "El Alia": "Secteur 8",
  "Ghar El Melh": "Secteur 8",
  "Ghezala": "Hors Secteur",
  "Mateur": "Hors Secteur",
  "Menzel Bourguiba": "Secteur 8",
  "Menzel Jemil": "Secteur 8",
  "Ras Jebel": "Secteur 8",
  "Sejenane": "Hors Secteur",
  "Tinja": "Secteur 8",
  "Utica": "Secteur 8",
  "Zarzouna": "Secteur 8"
 },
 "Gabès": {
  "Gabes": "Hors Secteur",
  "Ghannouch": "Hors Secteur",
  "Hamma": "Hors Secteur",
  "Mareth": "Hors Secteur",
  "Matmata": "Hors Secteur",
  "Menzel Habib": "Hors Secteur",
  "Metouia": "Hors Secteur"
 },
 "Gafsa": {
  "Belkhir": "Hors Secteur",
  "Gafsa": "Hors Secteur",
  "Guetar": "Hors Secteur",
  "Ksar": "Hors Secteur",
  "Mdhila": "Hors Secteur",
  "Metlaoui": "Hors Secteur",
  "Oum Larais": "Hors Secteur",
  "Redeyef": "Hors Secteur",
  "Sened": "Hors Secteur",
  "Sidi Aich": "Hors Secteur"
 },
 "Jendouba": {
  "Ain Draham": "Hors Secteur",
  "Balta": "Hors Secteur",
  "Bou Salem": "Hors Secteur",
  "Fernana": "Hors Secteur",
  "Ghardimaou": "Hors Secteur",
  "Jendouba": "Hors Secteur",
  "Oued Melliz": "Hors Secteur",
  "Tabarka": "Hors Secteur"
 },
 "Kairouan": {
  "Alaâ": "Hors Secteur",
  "Bouhajla": "Hors Secteur",
  "Chebika": "Hors Secteur",
  "Echrarda": "Hors Secteur",
  "Haffouz": "Hors Secteur",
  "Hajeb El Ayoun": "Hors Secteur",
  "Kairouan": "Hors Secteur",
  "Nasrallah": "Hors Secteur",
  "Oueslatia": "Hors Secteur",
  "Sbikha": "Hors Secteur"
 },
 "Kasserine": {
  "Ayoun": "Hors Secteur",
  "Ezzouhour": "Hors Secteur",
  "Feriana": "Hors Secteur",
  "Foussana": "Hors Secteur",
  "Hassi El Ferid": "Hors Secteur",
  "Hidra": "Hors Secteur",
  "Jedeliane": "Hors Secteur",
  "Kasserine": "Hors Secteur",
  "Magel Bel Abbes": "Hors Secteur",
  "Sbeitla": "Hors Secteur",
  "Sbiba": "Hors Secteur",
  "Thala": "Hors Secteur"
 },
 "Kebili": {
  "Douz": "Hors Secteur",
  "Faouar": "Hors Secteur",
  "Kebili": "Hors Secteur",
  "Souk El Ahed": "Hors Secteur"
 },
 "Kef": {
  "Dahmani": "Hors Secteur",
  "Es Sers": "Hors Secteur",
  "Jerissa": "Hors Secteur",
  "Kalaa Khasbat": "Hors Secteur",
  "Kalaat Senane": "Hors Secteur",
  "Kef East": "Hors Secteur",
  "Kef West": "Hors Secteur",
  "Ksour": "Hors Secteur",
  "Nebeur": "Hors Secteur",
  "Sakiet Sidi Youssef": "Hors Secteur",
  "Tajerouine": "Hors Secteur",
  "Touiref": "Hors Secteur"
 },
 "Mahdia": {
  "Boumerdes": "Hors Secteur",
  "Chebba": "Hors Secteur",
  "Chorbane": "Hors Secteur",
  "El Jam": "Hors Secteur",
  "Hbira": "Hors Secteur",
  "Ksour Essef": "Hors Secteur",
  "Mahdia": "Hors Secteur",
  "Melloulech": "Hors Secteur",
  "Ouled Chamekh": "Hors Secteur",
  "Sidi Alouane": "Hors Secteur",
  "Souassi": "Hors Secteur"
 },
 "Manouba": {
  "Borj El Amri": "Secteur 7",
  "Den Den": "Secteur 3",
  "Douar Hicher": "Secteur 3",
  "El Battan": "Secteur 7",
  "Jedaida": "Secteur 7",
  "Manouba": "Secteur 3",
  "Mornaguia": "Secteur 7",
  "Oued Ellil": "Secteur 3",
  "Tebourba": "Secteur 7",
  "Zahrouni": "Secteur 4"
 },
 "Medenine": {
  "Ben Gardane": "Hors Secteur",
  "Beni Khedache": "Hors Secteur",
  "Djerba Ajim": "Hors Secteur",
  "Djerba Houmt Souk": "Hors Secteur",
  "Djerba Midoun": "Hors Secteur",
  "Medenine": "Hors Secteur",
  "Sidi Makhlouf": "Hors Secteur",
  "Zarzis": "Hors Secteur"
 },
 "Monastir": {
  "Bekalta": "Hors Secteur",
  "Bembla": "Hors Secteur",
  "Beni Hassen": "Hors Secteur",
  "Jammel": "Hors Secteur",
  "Ksar Hellal": "Hors Secteur",
  "Ksibet El Mediouni": "Hors Secteur",
  "Moknine": "Hors Secteur",
  "Monastir": "Hors Secteur",
  "Ouerdanine": "Hors Secteur",
  "Sahline": "Hors Secteur",
  "Sayada-Lamta-Bou Hjar": "Hors Secteur",
  "Teboulba": "Hors Secteur",
  "Zeramdine": "Hors Secteur"
 },
 "Nabeul": {
  "Beni Khalled": "Secteur 9",
  "Beni Khiar": "Secteur 9",
  "Bou Argoub": "Secteur 9",
  "Dar Chaabane El Fehri": "Secteur 9",
  "El Mida": "Hors Secteur",
  "Grombalia": "Secteur 9",
  "Hammam Ghezaz": "Hors Secteur",
  "Hammamet": "Secteur 9",
  "Haouaria": "Hors Secteur",
  "Kelibia": "Hors Secteur",
  "Korba": "Secteur 9",
  "Menzel Bouzelfa": "Secteur 9",
  "Menzel Temime": "Hors Secteur",
  "Nabeul": "Secteur 9",
  "Soliman": "Secteur 6",
  "Takelsa": "Hors Secteur",
  "Tazarka": "Secteur 9"
 },
 "Sfax": {
  "Agareb": "Hors Secteur",
  "Bir Ali Ben Khelifa": "Hors Secteur",
  "El Amra": "Hors Secteur",
  "El Ghraiba": "Hors Secteur",
  "Hencha": "Hors Secteur",
  "Jebeniana": "Hors Secteur",
  "Kerkennah": "Hors Secteur",
  "Mahres": "Hors Secteur",
  "Menzel Chaker": "Hors Secteur",
  "Sakiet Eddaier": "Hors Secteur",
  "Sakiet Ezzit": "Hors Secteur",
  "Sfax Ville": "Hors Secteur",
  "Skhira": "Hors Secteur",
  "Thyna": "Hors Secteur"
 },
 "Sidi Bouzid": {
  "Bir El Hfay": "Hors Secteur",
  "Jelma": "Hors Secteur",
  "Mazzouna": "Hors Secteur",
  "Meknassi": "Hors Secteur",
  "Menzel Bouzaiene": "Hors Secteur",
  "Ouled Haffouz": "Hors Secteur",
  "Regueb": "Hors Secteur",
  "Sabalat Ouled Asker": "Hors Secteur",
  "Sidi Ali Ben Aoun": "Hors Secteur",
  "Sidi Bouzid": "Hors Secteur",
  "Souk Jedid": "Hors Secteur"
 },
 "Siliana": {
  "Bargou": "Hors Secteur",
  "Bouarada": "Hors Secteur",
  "El Aroussa": "Hors Secteur",
  "El Krib": "Hors Secteur",
  "Gaafour": "Hors Secteur",
  "Kesra": "Hors Secteur",
  "Makthar": "Hors Secteur",
  "Rouhia": "Hors Secteur",
  "Sidi Bourouis": "Hors Secteur",
  "Siliana": "Hors Secteur"
 },
 "Sousse": {
  "Akouda": "Hors Secteur",
  "Bouficha": "Hors Secteur",
  "Enfidha": "Hors Secteur",
  "Hammam Sousse": "Hors Secteur",
  "Hergla": "Hors Secteur",
  "Kalaa Kebira": "Hors Secteur",
  "Kalaa Sghira": "Hors Secteur",
  "Kondar": "Hors Secteur",
  "M'Saken": "Hors Secteur",
  "Sidi Bou Ali": "Hors Secteur",
  "Sidi El Heni": "Hors Secteur",
  "Sousse Jaouhara": "Hors Secteur",
  "Sousse Medina": "Hors Secteur",
  "Sousse Riadh": "Hors Secteur",
  "Sousse Sidi Abdelhamid": "Hors Secteur",
  "Zaouiet Ksibet Thrayet": "Hors Secteur"
 },
 "Tataouine": {
  "Bir Lahmar": "Hors Secteur",
  "Dhiba": "Hors Secteur",
  "Ghomrassen": "Hors Secteur",
  "Remada": "Hors Secteur",
  "Samar": "Hors Secteur",
  "Tataouine": "Hors Secteur"
 },
 "Tozeur": {
  "Degueche": "Hors Secteur",
  "Hazoua": "Hors Secteur",
  "Nefta": "Hors Secteur",
  "Tamaghza": "Hors Secteur",
  "Tozeur": "Hors Secteur"
 },
 "Tunis": {
  "Ain Zaghouan": "Secteur 1",
  "Aouina": "Secteur 1",
  "Bab Bhar": "Secteur 4",
  "Bab Souika": "Secteur 4",
  "Carthage": "Secteur 1",
  "Centre urbain nord": "Secteur 2",
  "Cité El Khadra": "Secteur 2",
  "El Agba": "Secteur 3",
  "El Hrairia": "Secteur 4",
  "El Kabaria": "Secteur 5",
  "El Manar 2": "Secteur 2",
  "El Menzah": "Secteur 2",
  "El Menzah 1": "Secteur 2",
  "El Menzah 2": "Secteur 2",
  "El Menzah 3": "Secteur 2",
  "El Menzah 4": "Secteur 2",
  "El Menzah 9": "Secteur 2",
  "El Omrane": "Secteur 4",
  "El Omrane Supérieur": "Secteur 3",
  "El Ouardia": "Secteur 5",
  "Ettahrir": "Secteur 3",
  "Ezzouhour": "Secteur 4",
  "Gammarth": "Secteur 1",
  "Jardin de carthage": "Secteur 1",
  "Jebel Jelloud": "Secteur 5",
  "La Goulette": "Secteur 1",
  "La Marsa": "Secteur 1",
  "Lac 1": "Secteur 2",
  "Lac 2": "Secteur 1",
  "Le Bardo": "Secteur 3",
  "Le Kram": "Secteur 1",
  "Medina": "Secteur 4",
  "Mutuelle Ville": "Secteur 2",
  "Sidi Bou Said": "Secteur 1",
  "Sidi El Béchir": "Secteur 5",
  "Sidi Hassine": "Secteur 4",
  "Sijoumi": "Secteur 4",
  "Tunis": "Secteur 4"
 },
 "Zaghouan": {
  "Bir Mchergua": "Hors Secteur",
  "Fahs": "Hors Secteur",
  "Nadhour": "Hors Secteur",
  "Saouaf": "Hors Secteur",
  "Zaghouan": "Hors Secteur",
  "Zriba": "Hors Secteur"
 }
}


TABLE_DOCTYPE = "Regle Livraison Ville"
TABLE_PARENT = "Regles Livraison"
CLE_CACHE = "sectorisation:table"


def _table_du_reglage():
    """{gouvernorat: {ville: secteur}} lu dans le réglage « Regles Livraison » (table des villes), dans l'ordre de la
    table ; {} sans site, sans table ou sans ligne."""
    import frappe

    if not getattr(frappe.local, "db", None):
        return {}
    try:
        lignes = frappe.db.sql(
            "select gouvernorat, ville, secteur from `tabRegle Livraison Ville` where parent = %s and parenttype = %s"
            " order by idx", (TABLE_PARENT, TABLE_PARENT))
    except Exception:
        return {}
    out = {}
    for g, v, s in lignes:
        if g and v and s:
            out.setdefault(g, {})[v] = s
    return out


def table():
    """LA table gouvernorat → ville → secteur (décision 03/12/2026) : celle du réglage « Règles de livraison », où l'on
    change le secteur d'une ville pour étendre la zone ; VILLES_PAR_GOUVERNORAT (ci-dessus) n'est plus que la liste de
    départ et le secours (sans site, réglage vide). Mémo par requête + cache redis, vidé à l'enregistrement du réglage."""
    import frappe

    memo = getattr(frappe.local, "_sectorisation_table", None)
    if memo is not None:
        return memo
    t = None
    try:
        if getattr(frappe.local, "db", None):
            t = frappe.cache().get_value(CLE_CACHE)
    except Exception:
        t = None
    if not t:
        t = _table_du_reglage()
        if t:
            try:
                frappe.cache().set_value(CLE_CACHE, t)
            except Exception:
                pass
    t = t or VILLES_PAR_GOUVERNORAT
    try:
        frappe.local._sectorisation_table = t
    except Exception:
        pass
    return t


def vider_cache():
    import frappe

    try:
        frappe.cache().delete_value(CLE_CACHE)
    except Exception:
        pass
    try:
        frappe.local._sectorisation_table = None
    except Exception:
        pass


def secteur_de(gouvernorat, ville):
    """Le secteur d'une ville, ou None si le couple est inconnu."""
    return (table().get(gouvernorat) or {}).get(ville)


# ------------------------------------------------------------------ noms


GOUVERNORATS = sorted(VILLES_PAR_GOUVERNORAT)


def normaliser_nom(nom):
    """« Gabés  », « GABES », « gabès » -> « gabes ». Accents, casse, ponctuation
    et espaces multiples effacés : deux graphies d'un même gouvernorat doivent
    se rencontrer."""
    import re
    import unicodedata

    sans_accent = "".join(
        c for c in unicodedata.normalize("NFD", (nom or "").strip().casefold())
        if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", sans_accent).strip()


def gouvernorat_proche(nom, seuil=0.8):
    """Le gouvernorat officiel correspondant à `nom`, même mal orthographié.

    « Monastire », « sousse », « Ben-Arous », « Gabes » retrouvent leur nom
    exact ; un mot sans rapport rend None plutôt qu'un voisin hasardeux — une
    zone attribuée au mauvais partenaire serait pire qu'une zone fermée.
    """
    from difflib import SequenceMatcher

    cible = normaliser_nom(nom)
    if not cible:
        return None
    par_norme = {normaliser_nom(g): g for g in GOUVERNORATS}
    if cible in par_norme:
        return par_norme[cible]
    # « Le Kef », « gouvernorat de Sousse » : le nom officiel est là, entouré
    # de mots de remplissage. On le reconnaît comme MOT ENTIER — « ben arous »
    # ne doit pas répondre à une recherche de « arous » seul, mais l'inverse
    # (nom officiel contenu dans la saisie) est sans ambiguïté.
    mots = set(cible.split())
    for norme, officiel in par_norme.items():
        if set(norme.split()) <= mots:
            return officiel
    meilleur, score = None, 0.0
    for norme, officiel in par_norme.items():
        r = SequenceMatcher(None, cible, norme).ratio()
        if r > score:
            meilleur, score = officiel, r
    return meilleur if score >= seuil else None
