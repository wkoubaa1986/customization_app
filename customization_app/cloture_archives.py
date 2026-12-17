"""Comparaison des versions comptables en mémoire. Aucun rattachement ni actualisation SMTP."""
from collections import Counter, defaultdict
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

import frappe

from customization_app.cloture_analyse import arr, dt, ref
from customization_app.cloture_lecture import enfants, groupe, index, lire, par_lot

DEBUT = "2026-07"
MAX_FICHIER = 128 * 1024 * 1024
MAX_LECTURE = 640 * 1024 * 1024
TYPES = ("Journal Entry", "Purchase Invoice", "Payment Entry")


def _fichier(nom, restant, parent=None, mois=None):
    """Refuser avant lecture les fichiers distants, hors périmètre, trop gros ou invisibles."""
    doc = frappe.get_doc("File", nom)
    doc.check_permission("read")
    if doc.is_folder or doc.is_remote_file or not doc.file_url:
        raise ValueError
    if mois:
        from bank_retenue_sync.facturation.archive import est_archive_du_mois
        if not doc.is_private or not est_archive_du_mois(doc.file_name, mois):
            raise ValueError
    elif (doc.attached_to_doctype, doc.attached_to_name) != parent:
        raise ValueError
    doc.validate_file_url()
    doc.validate_file_path()
    if not 0 < int(doc.file_size) <= min(MAX_FICHIER, restant[0]):
        raise ValueError
    contenu = doc.get_content()
    if isinstance(contenu, str):
        contenu = contenu.encode()
    if len(contenu) != int(doc.file_size):
        raise ValueError
    restant[0] -= len(contenu)
    return contenu


def _zip(envoi, restant, *, archive_seule=False):
    import json
    from bank_retenue_sync.facturation import archive as A

    mois = envoi["mois"]
    contenu = _fichier(envoi["fichier"], restant, mois=mois)
    if not archive_seule and sha256(contenu).hexdigest() != envoi["empreinte_zip"]:
        raise ValueError
    with ZipFile(BytesIO(contenu)) as z:
        noms = z.namelist()
        if (len(noms) != len(set(noms)) or len(noms) > 10000
                or sum(x.file_size for x in z.infolist()) > 256 * 1024**2
                or any(not n.startswith(mois + "/") or ".." in n.split("/") for n in noms)):
            raise ValueError
        chemin = A.chemin_manifeste(mois)
        if z.getinfo(chemin).file_size > 8 * 1024**2:
            raise ValueError
        man = json.loads(z.read(chemin))
        if A.defaut_du_manifeste(man, mois) or "factures" not in man:
            raise ValueError
        for titre in ("Facturation", "Liste des Charges", "Identification Bancaire", "Caisse espèces"):
            classeur = f"{mois}/{titre} {mois}.xlsx"
            if classeur not in noms or z.getinfo(classeur).file_size <= 0:
                raise ValueError
            # Lecture pour vérifier l'intégrité CRC, sans ouvrir de tableur ni exécuter de contenu.
            if not z.read(classeur).startswith(b"PK\x03\x04"):
                raise ValueError
        fichiers = {}
        for n in noms:
            if n.startswith(mois + "/Dépenses/") or n.startswith(mois + "/" + A.DOSSIER_PDF_FACTURES + "/"):
                if not 0 < z.getinfo(n).file_size <= MAX_FICHIER:
                    raise ValueError
                octets = z.read(n)
                if n.casefold().endswith(".pdf") and b"%PDF-" not in octets[:1024]:
                    raise ValueError
                fichiers[n] = sha256(octets).hexdigest()
        return man, fichiers


def _remises(r, envoi, restant, *, archive_seule=False):
    from bank_retenue_sync.facturation import archive as A
    man, fichiers = _zip(envoi, restant, archive_seule=archive_seule)
    mois = envoi["mois"]
    docs = {}
    for bloc in ("charges", "retards", "factures"):
        for e in man[bloc]:
            cle = (e["document_type"], e["document_name"])
            if cle in docs:
                raise ValueError
            scans = []
            if bloc == "factures":
                debut = f"{mois}/{A.DOSSIER_PDF_FACTURES}/{e['nom']} - "
                if sum(n.startswith(debut) and n.lower().endswith(".pdf") for n in fichiers) != 1:
                    r.alerte("pdf_absent_ou_ambigu", cle[1], mois=mois)
                    continue
            else:
                for piece in e["pieces"]:
                    prefixe = ""
                    if bloc == "retards":
                        prefixe = f"Retards {e['mois_origine']}/"
                    elif e["bloc"] == "retenues":
                        prefixe = "Retenue à la source Vente/"
                    elif piece.startswith("certificat_ras_"):
                        prefixe = "Retenue à la source Achat/"
                    chemin = f"{mois}/Dépenses/{prefixe}{piece}"
                    if chemin not in fichiers:
                        r.alerte("justificatif_absent_du_zip", cle[1], mois=mois)
                    else:
                        scans.append(fichiers[chemin])
            docs[cle] = (str(e["date"]), arr(e["ttc"]), Counter(scans), e.get("nom"))
    return docs


def _complements(envoi, pieces, restant):
    docs = {}
    for cle, rows in groupe_par_piece(pieces).items():
        impressions = [p for p in rows if p["impression"]]
        if len(impressions) != 1 or not impressions[0]["ttc_connu"]:
            raise ValueError
        p = impressions[0]
        scans = []
        for j in rows:
            blob = _fichier(j["fichier"], restant, ("BRS Envoi Comptable", envoi["name"]))
            if sha256(blob).hexdigest() != j["empreinte"]:
                raise ValueError
            if not j["impression"]:
                scans.append(j["empreinte"])
        docs[cle] = (str(p["date_piece"]), arr(p["ttc"]), Counter(scans), p["reference"])
    return docs


def groupe_par_piece(rows):
    out = defaultdict(list)
    for x in rows:
        out[x["document_type"], x["document_name"]].append(x)
    return out


def _journal(r, restant):
    from bank_retenue_sync.facturation.envois import mois_a_controler
    historique = mois_a_controler(r.mois, debut=DEBUT)
    filtres = {"mois": ["between", [DEBUT, r.mois]]}
    envois = lire("BRS Envoi Comptable",
                  "name mois statut fichier empreinte_zip envoye_le constitue_le email_queue "
                  "message_id nb_telechargements creation", filtres)
    pieces = groupe(enfants("BRS Envoi Piece",
                           "document_type document_name date_piece reference ttc_connu ttc impression fichier empreinte",
                           "BRS Envoi Comptable", index(envois), "pieces"), "parent")
    dossiers = index(lire("BRS Dossier Mensuel", "name statut date_envoi", {"name": filtres["mois"]}))
    retards = enfants("BRS Dossier Retardataire", "document_type document_name mois_origine",
                      "BRS Dossier Mensuel", dossiers, "retardataires")
    for x in retards:
        if dossiers[x["parent"]]["statut"] != "Envoyé":
            r.ajouter("changements", type="retard_prevu", reference=ref(x["document_name"]),
                      mois=str(x["mois_origine"])[:7], dossier=x["parent"])
            r.alerte("retard_non_prouve", x["document_name"])
    remis, mois_prouves, empreintes = {}, set(), set()
    archives = {}
    for e in sorted(envois, key=lambda x: (str(x["envoye_le"] or x["creation"]), x["name"])):
        nom, m = e["name"], e["mois"]
        statut = e["statut"] if e["statut"] in ("Envoyé", "Simulé", "En cours", "Échec") else "inconnu"
        trace = bool(statut == "Envoyé" and e["envoye_le"] and e["email_queue"] and e["message_id"])
        r.ajouter("envois", mois=m, reference=ref(nom), statut=statut, dossier=bool(e["fichier"]),
                  trace_erp=trace, date_envoi=str(e["envoye_le"])[:19] if trace else None,
                  complements=len(pieces[nom]), telechargements=int(e["nb_telechargements"] or 0))
        if m == r.mois:
            r.alerte("tentative_existante_ne_pas_renvoyer", nom)
        if not trace:
            r.alerte("envoi_non_prouve", nom, mois=m)
            continue
        try:
            if e["fichier"]:
                if e["empreinte_zip"] in empreintes or m in mois_prouves:
                    r.alerte("plusieurs_envois", nom, mois=m)
                empreintes.add(e["empreinte_zip"])
                docs = _remises(r, e, restant)
                archives[e["fichier"]] = docs
                remis.update(docs)
                mois_prouves.add(m)
            if pieces[nom]:
                complements = _complements(e, pieces[nom], restant)
                for cle in set(remis).intersection(complements):
                    r.alerte("complement_deja_remis_a_verifier", cle[1], mois=m)
                remis.update(complements)
            elif not e["fichier"]:
                raise ValueError
        except Exception:
            r.alerte("preuve_inaccessible_ou_invalide", nom, mois=m)
    for m in historique:
        if m not in mois_prouves and (m != r.mois or dossiers.get(m, {}).get("statut") == "Envoyé"):
            r.alerte("mois_sans_preuve_erp", mois=m)
    if dossiers.get(r.mois, {}).get("statut") == "Envoyé":
        r.alerte("mois_deja_marque")
    r.totaux["mois_avec_zip_trace"] = sorted(mois_prouves)
    return remis, archives


def _etat_generation(r, nom):
    from bank_retenue_sync.facturation.dossier import lire_etat
    try:
        etat = lire_etat(r.mois)
        if etat.get("statut") != "termine" or etat.get("fichier_id") != nom:
            r.alerte("etat_generation_non_confirme")
            return None
        if not isinstance(etat.get("erreurs"), list):
            raise ValueError
        erreurs = len(etat["erreurs"]) + int(bool(etat.get("erreur")))
        if erreurs:
            r.alerte("erreurs_generation_zip", nombre=erreurs)
        return erreurs
    except Exception:
        r.alerte("etat_generation_inaccessible")
        return None


def _dernier_zip(r, archives, restant):
    """Comparaison distincte, y compris quand aucune remise n'est établie."""
    from bank_retenue_sync.facturation.archive import est_archive_du_mois
    files = lire("File", "name file_name creation", {
        "is_private": 1, "is_folder": 0, "file_name": ["like", f"Dossier facturation {r.mois} %"]})
    candidats = sorted((x for x in files if est_archive_du_mois(x["file_name"], r.mois)),
                       key=lambda x: str(x["creation"]), reverse=True)
    if not candidats:
        r.alerte("archive_absente_ou_non_visible")
        return None
    dernier = candidats[0]
    if len(candidats) > 1 and dernier["creation"] == candidats[1]["creation"]:
        r.alerte("version_archive_ambigue")
        return None
    nom = dernier["name"]
    docs = archives.get(nom)
    if docs is None:
        docs = _remises(r, {"mois": r.mois, "fichier": nom}, restant, archive_seule=True)
    r.totaux["dernier_zip"] = dict(constitue_le=str(dernier["creation"])[:19], pieces=len(docs),
                                   trace_envoi=nom in archives, erreurs_generation=_etat_generation(r, nom))
    return docs


def _charges(r, societe, dates):
    """Population GL visible proche de charges.liste, sans lire les réglages privilégiés."""
    from bank_retenue_sync.facturation import charges as C
    from bank_retenue_sync.expenses.frais_lc import COMPTE_FRAIS_LC
    comptes = lire("Account", "name parent_account", {"company": societe})
    niveau = {x["name"] for x in comptes if x["parent_account"] == C.RACINE_DEPENSES}
    comptes_gl = (niveau | {x["name"] for x in comptes if x["parent_account"] in niveau}) - C.COMPTES_IGNORES
    if not niveau or not {C.COMPTE_ACHATS, C.COMPTE_RETENUES}.issubset(index(comptes)):
        r.alerte("plan_comptable_incomplet")
    comptes_gl.update((C.COMPTE_ACHATS, C.COMPTE_RETENUES, COMPTE_FRAIS_LC))
    recu = lire("Company", "stock_received_but_not_billed", {"name": societe})[0]["stock_received_but_not_billed"]
    if recu:
        comptes_gl.add(recu)
    gl = par_lot("GL Entry", "voucher_type voucher_no account", dict(company=societe, posting_date=dates,
                 is_cancelled=0), "account", comptes_gl)
    docs = {}
    for typ, champs in (("Purchase Invoice", "grand_total taxes_and_charges_deducted"),
                        ("Journal Entry", "total_credit"), ("Payment Entry", "paid_amount")):
        noms = {g["voucher_no"] for g in gl if g["voucher_type"] == typ}
        rows = par_lot(typ, "name posting_date " + champs, dict(company=societe, docstatus=1), "name", noms)
        if len(rows) != len(noms):
            r.alerte("charges_partiellement_visibles")
        for x in rows:
            valeur = (arr(x["grand_total"]) + arr(x["taxes_and_charges_deducted"]) if typ == "Purchase Invoice"
                      else arr(x["total_credit"]) if typ == "Journal Entry" else None)
            docs[typ, x["name"]] = (str(x["posting_date"]), valeur, None)
    if any(g["voucher_type"] not in TYPES for g in gl):
        r.alerte("mouvements_hors_perimetre_brs")
    return docs


def _comparer_piece(r, cle, actuelle, ancienne, scans):
    typ, nom = cle
    jour, valeur, numero = actuelle
    m = jour[:7]
    ecarts = []
    if ancienne is None:
        if m < r.mois or m in r.totaux.get("mois_avec_zip_trace", []):
            ecarts.append("absente_des_remises")
    else:
        date_avant, montant_avant, pieces_avant, numero_avant = ancienne
        if jour != date_avant or valeur != montant_avant or (numero and numero != numero_avant):
            ecarts.append("piece_modifiee")
        if typ != "Sales Invoice" and pieces_avant != scans:
            ecarts.append("justificatifs_modifies")
    if typ != "Sales Invoice":
        r.ajouter("charges", mois=m, type=typ, reference=ref(nom),
                  ttc=dt(valeur) if valeur is not None else None, remise_tracee=ancienne is not None)
        r.ajouter("justificatifs", mois=m, reference=ref(nom), actuels=sum(scans.values()),
                  remis=sum(ancienne[2].values()) if ancienne else None,
                  meme_contenu=bool(ancienne and scans and ancienne[2] == scans))
        if not scans:
            r.alerte("justificatif_absent_ou_exemption_a_verifier", nom, mois=m)
        if valeur is None:
            r.alerte("retenue_a_rapprocher", nom, mois=m)
    for code in ecarts:
        r.ajouter("changements", type=code, mois=m, reference=ref(nom))
        r.alerte(code, nom, mois=m)


def comparer(r, societe):
    from bank_retenue_sync.facturation.factures import nom_de_piece
    restant = [MAX_LECTURE]
    r.limites.extend(["Depuis juillet 2026, journal ERP Envoyé avec trace SMTP. Marquage manuel et simulation exclus.",
                      "Périmètre GL indicatif. Exemptions, financements, certificats indirects et exclusions à vérifier.",
                      "Comparaison des justificatifs par contenu. Les montants ne prouvent pas le détail d'une facture."])
    remis, archives = _journal(r, restant)
    try:
        dernier = _dernier_zip(r, archives, restant)
    except Exception:
        dernier = None
        r.alerte("derniere_archive_non_verifiable")
    dates = ["between", [DEBUT + "-01", r.fin]]
    actuels = _charges(r, societe, dates)
    factures = lire("Sales Invoice", "name posting_date grand_total custom_numero_facture",
                    dict(company=societe, is_opening="No", docstatus=1, posting_date=dates))
    for f in factures:
        jour = str(f["posting_date"])
        actuels["Sales Invoice", f["name"]] = (jour, arr(f["grand_total"]),
                                                nom_de_piece(jour[:7], f["custom_numero_facture"]))
    fichiers = defaultdict(list)
    for typ in TYPES:
        noms = [n for t, n in actuels if t == typ]
        for x in par_lot("File", "name attached_to_name", {"attached_to_doctype": typ, "is_folder": 0},
                         "attached_to_name", noms):
            fichiers[typ, x["attached_to_name"]].append(x["name"])
    for cle, doc in sorted(actuels.items(), key=lambda item: (item[1][0], item[0])):
        scans = Counter()
        for fichier in fichiers[cle]:
            try:
                scans[sha256(_fichier(fichier, restant, cle)).hexdigest()] += 1
            except Exception:
                r.alerte("justificatif_inaccessible", cle[1])
        _comparer_piece(r, cle, doc, remis.get(cle), scans)
        if dernier is not None and (doc[0][:7] == r.mois or cle in dernier):
            e = dernier.get(cle)
            if not e or e[0] != doc[0] or e[1] != doc[1] or (doc[2] and e[3] != doc[2]):
                r.alerte("ecart_dernier_zip", cle[1])
                r.ajouter("changements", type="ecart_dernier_zip", reference=ref(cle[1]), mois=doc[0][:7])
            if cle[0] != "Sales Invoice" and (not e or e[2] != scans):
                r.alerte("justificatifs_dernier_zip", cle[1])
                r.ajouter("changements", type="justificatifs_dernier_zip", reference=ref(cle[1]),
                          mois=doc[0][:7])
    if dernier is not None and set(dernier) - set(actuels):
        r.alerte("archive_piece_disparue_ou_non_visible", nombre=len(set(dernier) - set(actuels)))
    for cle in sorted(set(remis) - set(actuels)):
        # Une ancienne référence hors des droits ne doit pas être divulguée.
        r.ajouter("changements", type="disparue_ou_non_visible", mois=remis[cle][0][:7])
        r.alerte("disparue_ou_non_visible", mois=remis[cle][0][:7])
