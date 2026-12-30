"""Tests de l'encaissement des dettes depuis la caisse journalière (ticket #8).

Convention : `unittest.TestCase` pur, aucune base — comme `test_annulation_facture`.
Trois choses se testent ici, et ce sont les endroits où le bug vivait :

  - la RÈGLE qui écarte une dette dont la commande (ou la facture) est annulée,
    et l'ORDRE des refus opposés à la sélection ;
  - le Server Script « Traitement des encaissement » lu dans la fixture : il doit
    compiler, et ne plus recopier un lien BL/commande sans regarder le docstatus ;
  - le CONTRÔLE PRÉALABLE de ce même script, extrait de la fixture et EXÉCUTÉ sur
    un `frappe` factice — c'est le seul moyen de vérifier son comportement (une
    facture soumise que le traitement annulerait doit être refusée) sans site.

Le reste (échéanciers, paiements, recréation de facture) touche la comptabilité et
se vérifie en recette sur des cas réels.
"""
from __future__ import annotations

import ast
import copy
import inspect
import json
import os
from textwrap import dedent
import types
import unittest
from unittest.mock import Mock, patch

import frappe

from customization_app import caisse_encaissement_dettes as CED

FIXTURE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "fixtures", "server_script.json")
DIALOGUE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "customize_erpnext", "page", "caisse_journaliere",
                        "caisse_journaliere.js")
NOM_SCRIPT = "Traitement des encaissement"


def _script():
    """Le code du Server Script tel qu'il partira en production (fixture)."""
    with open(FIXTURE, encoding="utf-8") as f:
        for s in json.load(f):
            if s.get("name") == NOM_SCRIPT:
                return s["script"]
    raise AssertionError("Server Script « %s » absent de la fixture." % NOM_SCRIPT)


def _lignes_de_facture(arbre):
    """Le dict qui recopie une ligne dans la facture recréée, repéré par `dn_detail`."""
    for noeud in ast.walk(arbre):
        if isinstance(noeud, ast.Dict) and any(
                isinstance(c, ast.Constant) and c.value == "dn_detail" for c in noeud.keys):
            return {c.value: v for c, v in zip(noeud.keys, noeud.values)}
    raise AssertionError("Le bloc de recopie des lignes de facture est introuvable.")


def _bloc_controle(arbre):
    """Le contrôle préalable du script : le `if name:` qui refuse la dette dont le
    document est annulé — ou le sera par le traitement lui-même."""
    for noeud in ast.walk(arbre):
        if (isinstance(noeud, ast.If) and isinstance(noeud.test, ast.Name)
                and noeud.test.id == "name" and "statut_cible" in ast.unparse(noeud)):
            return ast.unparse(noeud)
    raise AssertionError("Le contrôle préalable est introuvable dans le script.")


class Refus(Exception):
    """Ce que `frappe.throw` lève dans le script."""


class _FrappeFactice:
    """Le strict nécessaire au contrôle préalable : `frappe.db.get_value` et
    `frappe.throw`. Les documents sont donnés en dur — aucune base n'est ouverte."""

    def __init__(self, documents):
        self.documents = documents          # {(doctype, nom): {champ: valeur}}
        self.db = self                      # `frappe.db.get_value` retombe ici
        self.utils = types.SimpleNamespace(flt=lambda v, p=None: round(float(v), p) if p else float(v))

    def get_value(self, doctype, nom, champ):
        return (self.documents.get((doctype, nom)) or {}).get(champ)

    def sql(self, requete, nom):
        """Les lignes « Dette non payée » de l'échéancier de la commande `nom` :
        données sous la clé ("Payment Schedule", nom) comme une liste de montants."""
        return [(m,) for m in (self.documents.get(("Payment Schedule", nom)) or [])]

    def throw(self, message):
        raise Refus(message)


def _boucle_des_avances(arbre):
    """La purge des avances mortes : le `for avance in …` de la recréation de facture."""
    for noeud in ast.walk(arbre):
        if (isinstance(noeud, ast.For) and isinstance(noeud.target, ast.Name)
                and noeud.target.id == "avance"):
            return ast.unparse(noeud)
    raise AssertionError("La purge des avances est introuvable dans le script.")


def _purger_avances(avances, documents):
    """Joue la purge de la fixture sur une table d'avances donnée → celles gardées."""
    boucle = _boucle_des_avances(ast.parse(_script(), NOM_SCRIPT))
    espace = {"frappe": _FrappeFactice(documents), "avances_vivantes": [],
              "new_invoice": types.SimpleNamespace(get=lambda champ: avances)}
    exec(compile(boucle, "purge des avances", "exec"), espace)  # noqa: S102
    return espace["avances_vivantes"]


def _avance(paiement, doctype="Payment Entry"):
    return types.SimpleNamespace(reference_type=doctype, reference_name=paiement)


def _executer_controle(documents, cible, dette="ACC-PAY-2026-00123",
                       enc="ENC-2026-00042", valeur=100.0, paye=None):
    """Joue le contrôle préalable du script de la fixture sur une dette donnée.
    `valeur` : le montant de la dette ; `paye` : ce que l'encaissement lui consacre
    (toute la dette par défaut — un paiement PARTIEL se dit en donnant moins)."""
    bloc = _bloc_controle(ast.parse(_script(), NOM_SCRIPT))
    espace = {"frappe": _FrappeFactice(documents), "name": cible,
              "ipay": types.SimpleNamespace(ref_paiement=dette, valeur=valeur),
              "doc": types.SimpleNamespace(name=enc),
              "somme_par_dette": {dette: valeur if paye is None else paye}}
    exec(compile(bloc, "controle prealable", "exec"), espace)  # noqa: S102


class TestMotifNonEncaissable(unittest.TestCase):
    """La règle : une dette dont le document est ANNULÉ ne s'encaisse pas — son
    paiement porterait un lien vers lui et Frappe le refuse."""

    def test_une_commande_soumise_est_encaissable(self):
        self.assertEqual(
            CED._motif_non_encaissable([("Sales Order", "SAL-ORD-2026-03325", 1)]), ("", ""))

    def test_une_commande_annulee_donne_un_motif_et_son_nom(self):
        self.assertEqual(
            CED._motif_non_encaissable([("Sales Order", "SAL-ORD-2026-03325", 2)]),
            (CED.MOTIF_COMMANDE_ANNULEE, "SAL-ORD-2026-03325"))

    def test_une_facture_annulee_donne_son_propre_motif(self):
        """Une dette d'ouverture pointe une facture, pas une commande : le motif
        affiché doit parler de la facture."""
        self.assertEqual(
            CED._motif_non_encaissable([("Sales Invoice", "ACC-SINV-2026-01068", 2)]),
            (CED.MOTIF_FACTURE_ANNULEE, "ACC-SINV-2026-01068"))

    def test_le_docstatus_en_chaine_est_compris(self):
        """`frappe.db.get_value` peut rendre le docstatus en chaîne."""
        self.assertEqual(CED._motif_non_encaissable([("Sales Order", "WEB1-007819", "2")]),
                         (CED.MOTIF_COMMANDE_ANNULEE, "WEB1-007819"))

    def test_une_commande_brouillon_n_est_pas_bloquee(self):
        """Un brouillon n'est pas annulé : il ne sert pas de lien `bl` (c'est
        `encaisser` qui s'en charge), mais il n'interdit pas l'encaissement."""
        self.assertEqual(CED._motif_non_encaissable([("Sales Order", "WEB1-007819", 0)]),
                         ("", ""))

    def test_une_dette_sans_document_reste_encaissable(self):
        """Le script sait la traiter par la référence de son paiement."""
        self.assertEqual(CED._motif_non_encaissable([]), ("", ""))
        self.assertEqual(CED._motif_non_encaissable([("", "", None), (None, None, None)]),
                         ("", ""))

    def test_la_facture_soumise_n_empeche_pas_de_voir_la_commande_annulee(self):
        """Le cas « Facturation Auto » : la dette porte la facture (soumise) ET la
        commande d'origine (annulée). C'est la commande qu'il faut nommer."""
        self.assertEqual(CED._motif_non_encaissable([
            ("Sales Invoice", "ACC-SINV-2026-01068", 1),
            ("Sales Order", "SAL-ORD-2026-03325", 2)]),
            (CED.MOTIF_COMMANDE_ANNULEE, "SAL-ORD-2026-03325"))

    def test_le_premier_document_annule_est_celui_qui_est_nomme(self):
        self.assertEqual(CED._motif_non_encaissable([
            ("Sales Invoice", "ACC-SINV-2026-01068", 2),
            ("Sales Order", "SAL-ORD-2026-03325", 2)]),
            (CED.MOTIF_FACTURE_ANNULEE, "ACC-SINV-2026-01068"))


def _dette(nom, montant=100.0, motif="", commande="SAL-ORD-2026-03325"):
    return {"name": nom, "montant": montant, "motif": motif, "commande": commande}


class TestSelectionPerimee(unittest.TestCase):
    """LE GARDE-FOU DU DOUBLE ENCAISSEMENT. La validation étant immédiate, rejouer
    une requête dont la réponse s'est perdue (réseau, double clic, retour arrière)
    ne doit RIEN pouvoir encaisser une seconde fois."""

    def test_rejouer_une_requete_deja_encaissee_est_refuse(self):
        """100 versés sur une dette de 200 : la dette d'origine a disparu, un
        reliquat de 100 l'a remplacée. La même requête rejouée retombait sur ce
        reliquat et encaissait 100 de plus, sans confirmation."""
        reliquat = _dette("PE-RELIQUAT", montant=100.0)
        choisies, refus = CED._trier_selection([reliquat], ["PE-1"])
        self.assertEqual(choisies, [])
        self.assertEqual(refus, (CED.REFUS_DISPARUES, ["PE-1"]))

    def test_une_seule_dette_disparue_refuse_toute_l_operation(self):
        """La liste a bougé : on ne devine pas ce que l'employé voulait vraiment."""
        restante = _dette("PE-2")
        choisies, refus = CED._trier_selection([restante], ["PE-1", "PE-2"])
        self.assertEqual(choisies, [])
        self.assertEqual(refus, (CED.REFUS_DISPARUES, ["PE-1"]))

    def test_le_refus_de_liste_perimee_passe_avant_les_autres(self):
        """Même si ce qui reste est par ailleurs bloqué, c'est le rechargement
        qu'il faut demander en premier."""
        bloquee = _dette("PE-2", motif=CED.MOTIF_COMMANDE_ANNULEE)
        _, refus = CED._trier_selection([bloquee], ["PE-1", "PE-2"])
        self.assertEqual(refus[0], CED.REFUS_DISPARUES)

    def test_sans_selection_le_repli_reste_permis(self):
        """L'appelant qui ne coche rien demande explicitement tout l'encaissable."""
        a = _dette("PE-1")
        choisies, refus = CED._trier_selection([a], [])
        self.assertEqual(choisies, [a])
        self.assertIsNone(refus)

    def test_un_client_vide_avec_selection_demande_un_rechargement(self):
        choisies, refus = CED._trier_selection([], ["PE-1"])
        self.assertEqual(choisies, [])
        self.assertEqual(refus, (CED.REFUS_DISPARUES, ["PE-1"]))


class TestTriDeLaSelection(unittest.TestCase):
    """L'ORDRE des refus : le motif détaillé passe avant « aucune dette encaissable »."""

    def test_la_selection_de_l_employe_est_respectee(self):
        a, b = _dette("PE-1"), _dette("PE-2")
        choisies, refus = CED._trier_selection([a, b], ["PE-2"])
        self.assertEqual(choisies, [b])
        self.assertIsNone(refus)

    def test_sans_selection_tout_l_encaissable_est_pris(self):
        a, b = _dette("PE-1"), _dette("PE-2", motif=CED.MOTIF_COMMANDE_ANNULEE)
        choisies, refus = CED._trier_selection([a, b], [])
        self.assertEqual(choisies, [a])
        self.assertIsNone(refus)

    def test_une_dette_annulee_cochee_est_refusee_avec_son_motif(self):
        bloquee = _dette("PE-2", motif=CED.MOTIF_COMMANDE_ANNULEE)
        choisies, refus = CED._trier_selection([_dette("PE-1"), bloquee], ["PE-1", "PE-2"])
        self.assertEqual(choisies, [])
        self.assertEqual(refus, (CED.REFUS_BLOQUEES, [bloquee]))

    def test_l_unique_dette_annulee_d_un_client_est_nommee(self):
        """Le défaut d'origine : le refus générique « aucune dette encaissable »
        partait le premier et l'employé n'apprenait ni laquelle ni pourquoi."""
        bloquee = _dette("PE-1", motif=CED.MOTIF_FACTURE_ANNULEE,
                         commande="ACC-SINV-2026-01068")
        choisies, refus = CED._trier_selection([bloquee], ["PE-1"])
        self.assertEqual(choisies, [])
        self.assertEqual(refus[0], CED.REFUS_BLOQUEES)
        self.assertEqual(refus[1], [bloquee])

    def test_un_client_sans_dette_recoit_le_refus_generique(self):
        self.assertEqual(CED._trier_selection([], []), ([], (CED.REFUS_AUCUNE, [])))

    def test_toutes_bloquees_sans_selection_donne_le_refus_generique(self):
        """Rien n'a été coché : aucune dette à nommer, le message générique suffit."""
        _, refus = CED._trier_selection(
            [_dette("PE-1", motif=CED.MOTIF_COMMANDE_ANNULEE)], [])
        self.assertEqual(refus, (CED.REFUS_AUCUNE, []))


class TestDetteFactureeAvecCommandeAnnulee(unittest.TestCase):
    """« Facturation Auto » recopie le paiement de dette en gardant `reference_no`
    (la COMMANDE) et en remplaçant ses références par la FACTURE. Commande annulée
    depuis, facture toujours soumise : la dette passait pour encaissable, était
    cochée, et la validation échouait plus tard sur la commande annulée.

    Les documents sont donnés en dur — `_document` est remplacé, aucune base n'est
    ouverte (même patron que `test_annulation_facture` avec `_capacite`).
    """

    COMMANDE = "SAL-ORD-2026-03325"
    FACTURE = "ACC-SINV-2026-01068"

    def setUp(self):
        self.documents = {
            ("Sales Invoice", self.FACTURE): frappe._dict(
                grand_total=161.0, posting_date="2026-06-30", docstatus=1),
            ("Sales Order", self.COMMANDE): frappe._dict(
                grand_total=161.0, transaction_date="2026-05-18", docstatus=2),
        }
        self._vrai = CED._document
        CED._document = lambda doctype, nom, champ: self.documents.get((doctype, nom))

    def tearDown(self):
        CED._document = self._vrai

    def _dette_facturee(self):
        """La dette telle que la rend la requête : la facture dans les références,
        la commande dans `reference_no`."""
        return CED._qualifier(frappe._dict(
            name="ACC-PAY-2026-00123", paid_amount=161.0, posting_date="2026-06-30",
            reference_no=self.COMMANDE, paid_to=CED.COMPTE_DETTES,
            party_name="AQUA SERVICE", commande=self.FACTURE))

    def test_la_commande_annulee_bloque_la_dette_et_est_nommee(self):
        dette = self._dette_facturee()
        # La dette reste rattachée à sa facture pour l'affichage…
        self.assertEqual(dette.commande, self.FACTURE)
        self.assertEqual(dette.commande_doctype, "Sales Invoice")
        # … mais c'est la commande annulée qui la bloque.
        self.assertEqual(dette.motif, CED.MOTIF_COMMANDE_ANNULEE)
        self.assertEqual(dette.document_bloquant, self.COMMANDE)

    def test_une_commande_soumise_laisse_la_dette_encaissable(self):
        self.documents[("Sales Order", self.COMMANDE)].docstatus = 1
        dette = self._dette_facturee()
        self.assertEqual(dette.motif, "")
        self.assertEqual(dette.document_bloquant, "")

    def test_le_dialogue_recoit_la_dette_comme_non_encaissable(self):
        """La réponse de `dettes_client` : la case sera grisée, motif et document
        à l'appui."""
        dette = self._dette_facturee()
        vrais = (frappe.only_for, frappe.get_meta, CED._dettes)
        frappe.only_for = lambda *a, **k: None
        frappe.get_meta = lambda doctype: types.SimpleNamespace(
            get_field=lambda champ: types.SimpleNamespace(options="Zitouna\nBIAT"))
        CED._dettes = lambda client: [dette]
        # `@frappe.whitelist()` enveloppe la méthode dans un contrôle de typage qui
        # lit `frappe.local.flags` : hors site, ce drapeau n'existe pas.
        sans_flags = not hasattr(frappe.local, "flags")
        if sans_flags:
            frappe.local.flags = frappe._dict(in_test=False)
        try:
            reponse = CED.dettes_client("AQUA SERVICE")
        finally:
            frappe.only_for, frappe.get_meta, CED._dettes = vrais
            if sans_flags:
                del frappe.local.flags
        ligne = reponse["dettes"][0]
        self.assertFalse(ligne["encaissable"])
        self.assertEqual(ligne["motif"], CED.MOTIF_COMMANDE_ANNULEE)
        self.assertEqual(ligne["document_bloquant"], self.COMMANDE)
        self.assertEqual(ligne["commande"], self.FACTURE)

    def test_l_encaissement_la_refuse(self):
        """Cochée malgré tout (ancien dialogue en cache, appel direct), elle est
        refusée avec son motif — pas encaissée puis mise en échec."""
        dette = self._dette_facturee()
        choisies, refus = CED._trier_selection([dette], [dette.name])
        self.assertEqual(choisies, [])
        self.assertEqual(refus, (CED.REFUS_BLOQUEES, [dette]))


class TestControlePrealableDuScript(unittest.TestCase):
    """Le contrôle préalable de la fixture, EXÉCUTÉ : ce qu'il laisse passer et ce
    qu'il refuse, avec le message rendu à l'employé."""

    def test_une_commande_soumise_passe(self):
        _executer_controle({("Sales Order", "SAL-ORD-2026-03325"): {"docstatus": 1}},
                           "SAL-ORD-2026-03325")

    def test_une_commande_annulee_est_refusee(self):
        with self.assertRaises(Refus) as levee:
            _executer_controle({("Sales Order", "SAL-ORD-2026-03325"): {"docstatus": 2}},
                               "SAL-ORD-2026-03325")
        self.assertIn("SAL-ORD-2026-03325", str(levee.exception))
        self.assertIn("ACC-PAY-2026-00123", str(levee.exception))
        self.assertIn("annule", str(levee.exception))

    def test_une_facture_d_ouverture_soumise_passe(self):
        """Le cas nominal d'une dette sans commande : le traitement n'y touche pas."""
        _executer_controle({("Sales Invoice", "ACC-SINV-2026-00007"):
                            {"docstatus": 1, "is_opening": "Yes"}},
                           "ACC-SINV-2026-00007")

    def test_une_facture_soumise_sans_commande_passe(self):
        """Dette posée sur une facture ordinaire (reliquat de facture mensuelle, timbre) :
        refusée jusqu'au 01/10/2026 (« sera annulee puis recreee »), elle est désormais payée
        directement sur sa facture — BEN Sassi BIOAQUA, ENC-01-10-2026-00001."""
        _executer_controle({("Sales Invoice", "ACC-SINV-2026-01046"):
                            {"docstatus": 1, "is_opening": "No"}},
                           "ACC-SINV-2026-01046")

    def test_une_facture_deja_annulee_est_refusee(self):
        with self.assertRaises(Refus) as levee:
            _executer_controle({("Sales Invoice", "ACC-SINV-2026-01068"):
                                {"docstatus": 2, "is_opening": "No"}},
                               "ACC-SINV-2026-01068")
        self.assertIn("ACC-SINV-2026-01068", str(levee.exception))

    def test_une_cible_inconnue_ne_bloque_pas(self):
        """Ni commande ni facture retrouvée : rien ne prouve qu'il y ait un problème."""
        _executer_controle({}, "VIEUX-REF-42")

    def test_un_paiement_partiel_passe_si_l_echeancier_porte_la_dette(self):
        _executer_controle({("Sales Order", "SAL-ORD-2026-02881"): {"docstatus": 1},
                            ("Payment Schedule", "SAL-ORD-2026-02881"): [244.023]},
                           "SAL-ORD-2026-02881", valeur=244.023, paye=73.207)

    def test_un_paiement_partiel_sans_ligne_d_echeancier_est_refuse(self):
        """ECONOMIQ, 01/10/2026 : échéancier « Dette non payée 280.028 », dette 244.023, payée
        73.207 → le reste (170.816) disparaissait sans message. Refus AVANT toute écriture,
        qui nomme la dette, la commande, l'échéancier réel et la sortie (payer en totalité)."""
        with self.assertRaises(Refus) as levee:
            _executer_controle({("Sales Order", "SAL-ORD-2026-02881"): {"docstatus": 1},
                                ("Payment Schedule", "SAL-ORD-2026-02881"): [280.028]},
                               "SAL-ORD-2026-02881", valeur=244.023, paye=73.207)
        message = str(levee.exception)
        for attendu in ("ACC-PAY-2026-00123", "SAL-ORD-2026-02881", "280.028", "244.023", "totalite"):
            self.assertIn(attendu, message)

    def test_le_meme_cas_paye_en_totalite_passe(self):
        """Sans reste à inscrire, l'échéancier n'a pas à porter la dette."""
        _executer_controle({("Sales Order", "SAL-ORD-2026-02881"): {"docstatus": 1},
                            ("Payment Schedule", "SAL-ORD-2026-02881"): [280.028]},
                           "SAL-ORD-2026-02881", valeur=244.023)


class TestContratDeValidation(unittest.TestCase):
    """Les DEUX contrats d'`encaisser` : l'ancien (brouillon puis `valider`) reste
    le défaut, le nouveau dialogue demande explicitement la validation immédiate.

    Sans cela, un dialogue resté ouvert au moment du déploiement recevrait un
    document DÉJÀ soumis et proposerait quand même de l'annuler : l'employé
    croirait avoir renoncé à une opération pourtant enregistrée.
    """

    def test_le_defaut_laisse_un_brouillon(self):
        self.assertEqual(
            inspect.signature(CED.encaisser).parameters["soumettre"].default, 0)

    def test_le_dialogue_demande_la_validation_immediate(self):
        with open(DIALOGUE, encoding="utf-8") as f:
            js = f.read()
        appel = js[js.index('method: API + ".encaisser"'):][:600]
        self.assertIn("soumettre: 1", appel)


class TestLectureDePhotoTolerante(unittest.TestCase):
    """`_comparer_photo` tourne APRÈS le commit : elle ne doit jamais lever.

    Le modèle est censé rendre un objet JSON ; « null », « [] » ou un nombre
    passent pourtant `json.loads`, et un `.get` dessus casserait alors que
    l'encaissement est définitivement enregistré.
    """

    def setUp(self):
        # `_()` et `flt(x, 3)` ont besoin d'un site : on les neutralise, seule la
        # LOGIQUE se teste ici (même parti pris que les autres tests du dépôt).
        self._vrais = (CED._, CED.flt)
        CED._ = lambda message: message
        CED.flt = lambda valeur, precision=None: float(valeur)
        self.piece = {"mode": "Chèque", "montant": 161.0, "numero": "1234567"}

    def tearDown(self):
        CED._, CED.flt = self._vrais

    def _comparer(self, lu):
        return CED._comparer_photo(lu, self.piece, "chèque n°1234567", "chèque")

    def test_une_reponse_qui_n_est_pas_un_objet_donne_un_avertissement(self):
        for lu in (None, [], "illisible", 12, True):
            avert = self._comparer(lu)
            self.assertEqual(len(avert), 1, "réponse %r" % (lu,))
            self.assertIn("exploitable", avert[0])

    def test_un_objet_vide_ne_reproche_rien(self):
        self.assertEqual(self._comparer({}), [])

    def test_une_photo_declaree_illisible_est_signalee(self):
        self.assertEqual(len(self._comparer({"lisible": False})), 1)

    def test_un_numero_different_est_signale(self):
        avert = self._comparer({"numero": "9999999"})
        self.assertEqual(len(avert), 1)
        self.assertIn("9999999", avert[0])

    def test_un_montant_different_est_signale(self):
        avert = self._comparer({"montant": 200})
        self.assertEqual(len(avert), 1)
        self.assertIn("200", avert[0])

    def test_un_montant_illisible_ne_reproche_rien(self):
        self.assertEqual(self._comparer({"montant": None, "numero": None}), [])


class TestAvertissementsApresSoumission(unittest.TestCase):
    """Une panne de la lecture des photos ne doit PAS ressembler à un échec
    d'encaissement : le paiement est déjà enregistré, l'employé recommencerait."""

    def setUp(self):
        self._vrais = (CED._, CED._verifier_photo, frappe.log_error)
        CED._ = lambda message: message
        frappe.log_error = lambda **kwargs: None
        self.pieces = [{"mode": "Chèque", "montant": 161.0, "numero": "1234567",
                        "photo": "data:image/jpeg;base64,xxx"}]

    def tearDown(self):
        CED._, CED._verifier_photo, frappe.log_error = self._vrais

    def test_une_exception_devient_un_avertissement(self):
        def casse(piece):
            raise AttributeError("'NoneType' object has no attribute 'get'")

        CED._verifier_photo = casse
        avert = CED._avertissements_photos(self.pieces)
        self.assertEqual(len(avert), 1)
        self.assertIn("l'encaissement est bien enregistré", avert[0])

    def test_une_panne_du_journal_ne_casse_pas_non_plus(self):
        """Journaliser touche la base : après le commit, elle peut aussi refuser."""
        def casse(piece):
            raise RuntimeError("modèle indisponible")

        CED._verifier_photo = casse
        frappe.log_error = lambda **kwargs: (_ for _ in ()).throw(RuntimeError("db"))
        self.assertEqual(len(CED._avertissements_photos(self.pieces)), 1)

    def test_les_especes_et_les_pieces_sans_photo_sont_ignorees(self):
        CED._verifier_photo = lambda piece: ["jamais"]
        self.assertEqual(CED._avertissements_photos([
            {"mode": "Espèces", "montant": 50.0, "numero": "", "photo": None},
            {"mode": "Chèque", "montant": 50.0, "numero": "1234567", "photo": None},
        ]), [])

    def test_les_avertissements_normaux_remontent(self):
        CED._verifier_photo = lambda piece: ["chèque n°1234567 : photo illisible."]
        self.assertEqual(CED._avertissements_photos(self.pieces),
                         ["chèque n°1234567 : photo illisible."])

    def test_details_techniques_en_texte_meme_si_un_message_est_illisible(self):
        illisible = Mock()
        illisible.__str__ = Mock(side_effect=ValueError("erreur interne"))
        messages = [dict(message="<a href='/test'>A &amp; B</a>", primary_action={"label": "Ouvrir"}),
                    dict(message=None), illisible, "Paiement réaffecté"]
        with patch.object(frappe.local, "message_log", messages, create=True):
            self.assertEqual(CED._messages_techniques(),
                             ["A & B", "Message technique illisible.", "Paiement réaffecté"])
            self.assertEqual(CED._messages_techniques(), [])


class TestPurgeDesAvancesMortes(unittest.TestCase):
    """LA cause du refus vu sur ENC-09-09-2026-00001 : « Impossible de lier le
    document annulé – Ligne #2 : Nom de référence : ACC-PAY-2026-03539 ».

    `copy_doc` recopie la table des paiements anticipés de la facture ; ses lignes
    pointent des Payment Entry, et un paiement annulé (ou supprimé) y reste inscrit
    — l'annulation avec `ignore_links` ne nettoie pas la facture. La facture
    recréée ne doit garder que les avances dont le paiement est ENCORE soumis.
    """

    VIVANT = "ACC-PAY-2026-04000"
    ANNULE = "ACC-PAY-2026-03539"
    SUPPRIME = "ACC-PAY-2026-03540"

    def setUp(self):
        self.documents = {
            ("Payment Entry", self.VIVANT): {"docstatus": 1},
            ("Payment Entry", self.ANNULE): {"docstatus": 2},
        }

    def test_une_avance_dont_le_paiement_est_soumis_est_gardee(self):
        gardees = _purger_avances([_avance(self.VIVANT)], self.documents)
        self.assertEqual([a.reference_name for a in gardees], [self.VIVANT])

    def test_l_avance_du_paiement_annule_est_ecartee(self):
        gardees = _purger_avances(
            [_avance(self.VIVANT), _avance(self.ANNULE)], self.documents)
        self.assertEqual([a.reference_name for a in gardees], [self.VIVANT])

    def test_l_avance_d_un_paiement_supprime_est_ecartee(self):
        """Le script supprime les anciennes dettes : le lien ne pointe plus rien."""
        gardees = _purger_avances([_avance(self.SUPPRIME)], self.documents)
        self.assertEqual(gardees, [])

    def test_une_ligne_sans_reference_est_ecartee(self):
        gardees = _purger_avances([_avance("", doctype="")], self.documents)
        self.assertEqual(gardees, [])

    def test_une_table_vide_ne_casse_pas(self):
        self.assertEqual(_purger_avances([], self.documents), [])


class TestRecopieDesPaiements(unittest.TestCase):
    """Joue le script entier, sans dette à créer et avec un seul titre à encaisser."""

    def setUp(self):
        self.commandes = {}
        self.messages = []
        self.soumis = []
        self.frappe = _FrappeFactice({})
        self.frappe.utils.nowdate = lambda: "2026-12-16"
        self.frappe.msgprint = self.messages.append
        self.frappe.exists = lambda dt, nom: dt == "Payment Entry" and nom == "PE"
        self.frappe.get_value = self.lire_commande
        self.frappe.delete_doc = Mock()
        self.frappe.new_doc = self.nouveau
        self.reglages = frappe._dict(so_required="Yes", dn_required="Yes", save=Mock())
        self.frappe.get_doc = self.document

    def document(self, dt, nom=None):
        if dt == "Sales Order":
            return self.commandes[nom]
        if dt == "Payment Schedule":
            return self.echeance
        return {"Selling Settings": self.reglages, "Payment Entry": self.original}[dt]

    def nouveau(self, dt):
        piece = frappe._dict(name="COPIE", insert=Mock(), save=Mock(), references=[])
        if dt == "Payment Schedule":
            self.echeance = piece
        piece.set = piece.__setitem__
        piece.append = lambda champ, ligne: piece[champ].append(ligne)
        piece.submit = lambda: self.soumis.append(piece)
        return piece

    def lire_commande(self, dt, nom, champs, as_dict):
        self.assertEqual(self.original.docstatus, 2, "relire l'avance après annulation")
        self.assertEqual(dt, "Sales Order")
        self.assertTrue(as_dict)
        if nom in self.commandes:
            return frappe._dict({k: self.commandes[nom].get(k) for k in champs})

    def encaisser(self, branche, lignes, statut="Versé"):
        self.soumis.clear()
        self.messages.clear()
        refs = [frappe._dict(reference_doctype="Sales Invoice" if nom.startswith("INV") else "Sales Order",
                             reference_name=nom, allocated_amount=montant,
                             total_amount=montant, outstanding_amount=montant) for nom, montant in lignes]
        total = round(sum(r.allocated_amount for r in refs), 3)
        self.original = frappe._dict(name="PE", references=refs, flags=frappe._dict(), docstatus=1,
                                     payment_type="Receive", paid_amount=total, received_amount=total,
                                     party="Client", reference_no="REF")
        self.original.cancel = lambda: self.original.update(docstatus=2)

        def copier(original):
            piece = self.nouveau("Payment Entry")
            piece.update(references=copy.deepcopy(original.references), reference_no=original.reference_no,
                         paid_amount=original.paid_amount, received_amount=original.received_amount)
            return piece

        self.frappe.copy_doc = copier
        doc = frappe._dict(chèques_a_encaisser=[], traite_bancaire_a_encaissées=[],
                           livraison_aramex_a_encaisser=[], dette_client=[], dettes_a_encaisser=[])
        ligne = frappe._dict(ref_paiement="PE", statut=statut, bon_remise="BR", date="2026-12-16",
                             type=branche, n_virement="V", n_chèque="C", banque="B", valeur_du_cheque=total)
        if branche == "chèque":
            doc.chèques_a_encaisser.append(ligne)
        elif branche == "traite":
            doc.traite_bancaire_a_encaissées.append(ligne)
        else:
            doc.livraison_aramex_a_encaisser.append(ligne)
        exec(compile(_script(), NOM_SCRIPT, "exec"), {"frappe": self.frappe}, {"doc": doc})  # noqa: S102
        piece, = self.soumis
        self.assertEqual((piece.paid_amount, piece.received_amount), (total, total))
        return piece

    def test_cheque_et_traite_seules_les_commandes_facturees_restent_non_affectees(self):
        self.commandes = {
            "SO-1": dict(status="Completed", per_billed=100),
            "SO-2": dict(status="To Deliver", per_billed=99.99),
            "SO-3": dict(status="To Bill", per_billed=0, grand_total=10, advance_paid=8),
        }
        for branche in ("chèque", "traite"):
            with self.subTest(branche=branche):
                piece = self.encaisser(branche, [("SO-1", 1.001), ("SO-2", .001), ("SO-3", 2),
                                                 ("INV-1", 3), ("INV-1", 4)])
                self.assertEqual([(r.reference_name, r.allocated_amount) for r in piece.references],
                                 [("SO-3", 2), ("INV-1", 7)])
                self.assertEqual(round(piece.paid_amount - sum(r.allocated_amount for r in piece.references), 3),
                                 1.002)
                self.assertIn("1,001 laissé non affecté : la commande SO-1 est déjà facturée.", self.messages)

    def test_reste_insuffisant_apres_cumul_et_commande_cloturee_ou_absente(self):
        self.commandes = {
            "SO-1": dict(status="To Bill", per_billed=0, grand_total=10, advance_paid=9),
            "SO-2": dict(status="Closed", per_billed=0),
        }
        piece = self.encaisser("chèque", [("SO-1", .5), ("SO-1", .501), ("SO-2", 4), ("SO-3", 8)])
        self.assertFalse(piece.references)
        self.assertIn("1,001 laissé non affecté : la commande SO-1 a un reste insuffisant.", self.messages)

    def test_aramex_virement_et_cheque_ne_reprennent_pas_une_commande_soldee(self):
        self.commandes = {"SO-1": dict(status="Completed", per_billed=100)}
        for mode in ("Virement", "Chèque"):
            with self.subTest(mode=mode):
                piece = self.encaisser(mode, [("SO-1", 20)])
                self.assertFalse(piece.references)
                self.assertIn("20,000 laissé non affecté : la commande SO-1 est déjà facturée.", self.messages)

    def test_aramex_conserve_la_commande_ouverte_et_son_echeancier(self):
        for mode in ("Virement", "Chèque"):
            with self.subTest(mode=mode):
                commande = frappe._dict(name="SO-1", status="To Bill", per_billed=0,
                                        grand_total=25, advance_paid=5, save=Mock())
                self.commandes = {"SO-1": commande}
                piece = self.encaisser(mode, [("SO-1", 20)])
                self.assertEqual(piece.references[0].reference_name, "SO-1")
                self.assertEqual(commande.advance_paid, 5)
                self.assertEqual(commande.payment_schedule[0].payment_amount, 20)

    def test_le_compte_partenaire_est_conserve_meme_si_la_commande_est_ecartee(self):
        affectation = next(n for n in ast.parse(_script()).body if isinstance(n, ast.Assign)
                           and n.targets[0].id == "user_partener")
        partenaire, compte = next(iter(ast.literal_eval(affectation.value).items()))
        self.commandes = {"SO-1": dict(status="Completed", per_billed=100, owner=partenaire)}
        piece = self.encaisser("traite", [("SO-1", 10)])
        self.assertFalse(piece.references)
        self.assertEqual(piece.paid_to, compte)

    def test_un_impaye_garde_son_compte(self):
        piece = self.encaisser("chèque", [("INV-1", 10)], statut="Sans provision")
        self.assertEqual(piece.paid_to, "Chèques sans provision - A&S")
        self.assertEqual(piece.references[0].reference_name, "INV-1")


class TestFixtureTraitementDesEncaissements(unittest.TestCase):
    """Le Server Script de la fixture — le code qui a levé « Impossible de lier le
    document annulé » en production."""

    def setUp(self):
        self.script = _script()
        self.arbre = ast.parse(self.script, NOM_SCRIPT)

    def test_le_script_compile(self):
        compile(self.script, NOM_SCRIPT, "exec")

    def test_les_reglages_de_vente_sont_restaures_meme_en_cas_d_echec(self):
        """Le script d'événement restaure les réglages et laisse l'appelant annuler la transaction."""
        sauvegardes = []
        reglages = frappe._dict(so_required="Yes", dn_required="Yes")
        reglages.save = lambda: sauvegardes.append((reglages.so_required, reglages.dn_required))
        faux = _FrappeFactice({})
        faux.get_doc = Mock(side_effect=[reglages, Refus("échec du chèque")])
        doc = frappe._dict(chèques_a_encaisser=[frappe._dict(ref_paiement="PE")])
        with self.assertRaisesRegex(Refus, "échec du chèque"):
            exec(compile(self.script, NOM_SCRIPT, "exec"), {"frappe": faux}, {"doc": doc})  # noqa: S102
        self.assertEqual(sauvegardes, [("No", "No"), ("Yes", "Yes")])

    def test_le_script_compile_dans_le_bac_a_sable(self):
        """Le compilateur de Frappe (RestrictedPython) est plus strict que `compile` :
        `frappe._dict` y est refusé (nom commençant par « _ ») — erreur vue le 01/10/2026
        en écrivant l'imputation sur facture recréée, invisible à `compile`."""
        from RestrictedPython import compile_restricted
        from frappe.utils.safe_exec import FrappeTransformer
        compile_restricted(self.script, filename=NOM_SCRIPT, policy=FrappeTransformer)

    def test_une_dette_sans_commande_ne_fait_pas_recreer_sa_facture(self):
        """La facture n'entre dans `invoice_to_cancel` que pour une dette AVEC commande."""
        self.assertIn("dette_sur_facture = not frappe.db.exists(\"Sales Order\", cible_dette)", self.script)
        self.assertIn("not(iref.reference_name in invoice_to_cancel) and not dette_sur_facture", self.script)

    def test_l_avance_de_commande_ne_se_corrige_que_sur_une_commande(self):
        """Une cible facture (dette sans commande) n'a pas d'avance de commande : chaque
        `Sales_i.advance_paid` doit être sous `if Sales_i:`, et `Sales_i` n'est lu
        comme commande que s'il en est une."""
        lignes = self.script.split("\n")
        for i, ligne in enumerate(lignes):
            if "Sales_i.advance_paid=" in ligne:
                self.assertEqual(lignes[i - 1].strip(), "if Sales_i:", "ligne %d" % (i + 1))
            if "Sales_i=frappe.get_doc('Sales Order',sales_order)" in ligne:
                self.assertIn("if frappe.db.exists(\"Sales Order\", sales_order) else None", ligne)

    def test_la_commande_d_une_dette_vient_des_references_du_paiement(self):
        """`bl` vide (libellé « Aramex N: 0000 »…) : la commande se lit sur le paiement, sinon la
        dette passait par la branche « facture » et un paiement partiel plantait (« Payment
        Schedule … not found » : Amina, Haythem, Hichem, LIMPID'EAU)."""
        self.assertIn('commande_dette=ipay.bl', self.script)
        self.assertIn('PE.references[0].reference_doctype=="Sales Order"', self.script)
        self.assertRegex(self.script, r'if commande_dette:\n\s+SO=frappe\.get_doc\("Sales Order",commande_dette\)')

    def test_la_barriere_d_avance_laisse_la_place_du_montant(self):
        """`advance_paid` n'est qu'une barrière recalculée par ERPNext ; l'annulation de la facture
        a pu la gonfler au-delà du total (réaffectation au prorata) → « already been fully paid »
        sur un paiement partiel. Chaque affectation ouvre au moins sa place."""
        self.assertEqual(self.script.count("Sales_i.advance_paid=min(Sales_i.advance_paid-round("), 5)
        self.assertEqual(self.script.count("Sales_dette.advance_paid=min(Sales_dette.advance_paid-round("), 1)
        self.assertEqual(self.script.count("Sales_i.advance_paid=Sales_i.advance_paid-round("), 0)

    def test_les_paiements_detaches_sont_reimputes_et_gardent_leur_commande(self):
        """Un paiement que le hook ne peut pas réémettre (chèque impayé régularisé : CFP,
        ACC-PAY-2026-07069) restait détaché : facture à nouveau due, argent non alloué. Il est
        réimputé à la facture recréée, et celle-ci n'absorbe pas sa part de commande."""
        self.assertIn("paiements_de_facture[invoice]=frappe.db.sql(", self.script)
        self.assertIn("devenu_libre", self.script)
        self.assertIn("detaches[invoice].append(ligne_pf[0])", self.script)
        apres_insert = self.script[self.script.index("new_invoice.insert()\n"):]
        self.assertIn("new_invoice.allocate_advances_automatically=0", apres_insert)
        self.assertLess(apres_insert.index("new_invoice.allocate_advances_automatically=0"), apres_insert.index("new_invoice.submit()"))

    def test_la_part_d_une_facture_recreee_est_imputee_apres_recreation(self):
        """Une dette sans commande dont la facture est recréée pour d'autres dettes : sa part
        est mise de côté (`a_imputer`) puis rapprochée de la facture recréée."""
        # 4 pièces + espèces + reliquat de dette + paiements détachés par l'annulation de la facture
        self.assertEqual(self.script.count("a_imputer.append("), 7)
        self.assertIn("factures_recreees[invoice]=new_invoice.name", self.script)
        fin = self.script[self.script.index("factures_recreees[invoice]=new_invoice.name"):]
        self.assertIn("frappe.new_doc(\"Payment Reconciliation\")", fin)
        self.assertIn("rapp.reconcile_allocations()", fin)
        self.assertLess(fin.index("rapp.reconcile_allocations()"), fin.index("selling_settings.so_required=original_so"))

    def test_les_liens_bl_et_commande_passent_par_une_variable(self):
        """Recopier `item.delivery_note` tel quel est ce qui reliait un BL annulé."""
        lignes = _lignes_de_facture(self.arbre)
        for champ in ("sales_order", "delivery_note"):
            self.assertIsInstance(
                lignes[champ], ast.Name,
                "Le lien %s doit passer par une variable filtrée sur le docstatus." % champ)

    def test_le_lien_n_est_recopie_que_si_le_document_est_soumis(self):
        affectations = {n.targets[0].id: ast.unparse(n.value)
                        for n in ast.walk(self.arbre)
                        if isinstance(n, ast.Assign) and len(n.targets) == 1
                        and isinstance(n.targets[0], ast.Name)}
        for champ, doctype in (("sales_order", "Sales Order"),
                               ("delivery_note", "Delivery Note")):
            source = affectations[_lignes_de_facture(self.arbre)[champ].id]
            self.assertIn(doctype, source)
            self.assertIn("docstatus", source)
            self.assertIn("== 1", source)

    def test_les_details_de_ligne_suivent_leur_parent(self):
        """`so_detail`/`dn_detail` sont des Data : gardés seuls, ils désigneraient
        une ligne d'un document que la facture ne référence plus."""
        lignes = _lignes_de_facture(self.arbre)
        for champ in ("so_detail", "dn_detail"):
            self.assertIsInstance(lignes[champ], ast.IfExp,
                                  "%s doit être conditionné au lien de son parent." % champ)

    def test_le_script_refuse_une_dette_dont_le_document_est_annule(self):
        """Le contrôle vient AVANT toute écriture, et nomme la dette et le document."""
        self.assertIn("est annule, il ne peut plus recevoir de paiement", self.script)
        controle = self.script.index("statut_cible")
        self.assertLess(controle, self.script.index("Payement_left={}"),
                        "Le contrôle doit précéder la réécriture des échéanciers.")

    def test_les_avances_sont_purgees_avant_de_recreer_la_facture(self):
        """Purger après l'insert ne servirait à rien : c'est l'insert qui refuse le
        lien vers le paiement annulé. (Sur les lignes, pas sur le texte : les
        commentaires du script citent `new_invoice.insert()`.)"""
        purge = min(n.lineno for n in ast.walk(self.arbre)
                    if isinstance(n, ast.Assign)
                    and ast.unparse(n.targets[0]) == "new_invoice.advances")
        insert = min(n.lineno for n in ast.walk(self.arbre)
                     if isinstance(n, ast.Call)
                     and ast.unparse(n.func) == "new_invoice.insert")
        self.assertLess(purge, insert)


if __name__ == "__main__":
    unittest.main()


class TestModesCarteEtVirement(unittest.TestCase):
    """Carte de crédit (ticket TPE) et Virement (référence) — demande utilisateur
    16/09/2026. L'argent va directement en banque : la RÉFÉRENCE est obligatoire,
    la photo ne l'est plus (aucun papier à remettre) ; chèque et traite gardent
    leurs règles. Le Server Script doit connaître la carte, sinon elle tomberait
    dans la branche « virement » et perdrait son mode."""

    def setUp(self):
        self._vrais = (CED._, CED.frappe.throw, CED.flt)
        CED._ = lambda message: message
        CED.flt = lambda valeur, precision=None: float(valeur or 0)

        def _throw(message, *a, **k):
            raise Refus(message)
        CED.frappe.throw = _throw

    def tearDown(self):
        CED._, CED.frappe.throw, CED.flt = self._vrais

    def test_les_cinq_modes_sont_offerts(self):
        self.assertEqual(CED.MODES, ("Espèces", "Chèque", "Traite bancaire",
                                     "Carte de crédit", "Virement"))
        self.assertEqual(CED.MODES_PAPIER, ("Chèque", "Traite bancaire"))

    def test_une_carte_sans_photo_passe_avec_son_ticket(self):
        lignes = CED._valider_paiements(
            [{"mode": "Carte de crédit", "montant": 54, "n_piece": "TPE-0421"}])
        self.assertEqual(lignes[0]["numero"], "TPE-0421")
        self.assertEqual(lignes[0]["banque"], "")

    def test_un_virement_sans_photo_passe_avec_sa_reference(self):
        lignes = CED._valider_paiements(
            [{"mode": "Virement", "montant": 120, "n_piece": "FT26260ABCDE", "banque": "BIAT"}])
        self.assertEqual(lignes[0]["numero"], "FT26260ABCDE")

    def test_la_reference_reste_obligatoire(self):
        for mode in ("Carte de crédit", "Virement"):
            with self.assertRaises(Refus) as cm:
                CED._valider_paiements([{"mode": mode, "montant": 10, "n_piece": ""}])
            self.assertIn("3 à 30", str(cm.exception))

    def test_le_cheque_exige_toujours_sa_photo(self):
        with self.assertRaises(Refus) as cm:
            CED._valider_paiements([{"mode": "Chèque", "montant": 10, "n_piece": "1234567",
                                     "banque": "BIAT"}])
        self.assertIn("photo", str(cm.exception))

    def test_la_verification_photo_ignore_carte_et_virement(self):
        # Même avec une photo jointe, rien à confronter : pas d'appel au modèle.
        avert = CED._avertissements_photos(
            [{"mode": "Virement", "numero": "FT1", "montant": 5, "photo": "data:image/png;base64,x"},
             {"mode": "Carte de crédit", "numero": "T1", "montant": 5, "photo": "data:image/png;base64,x"}])
        self.assertEqual(avert, [])

    def test_le_script_porte_la_branche_carte(self):
        script = _script()
        compile(script, NOM_SCRIPT, "exec")
        self.assertIn('payement.type=="Carte de crédit"', script)
        self.assertIn('pe.mode_of_payment = "Carte de crédit"', script)
        self.assertIn('new_pay.mode_of_payment="Carte de crédit"', script)
        self.assertIn("'CB':{}", script)
        # Le virement sans banque ne produit plus « REF -  ».
        self.assertIn("""(iCHQ['V']+" - "+iCHQ['Bank']) if iCHQ['Bank'] else iCHQ['V']""", script)

    def test_les_tables_enfants_acceptent_les_nouveaux_modes(self):
        chemin = os.path.join(os.path.dirname(FIXTURE), "property_setter.json")
        with open(chemin, encoding="utf-8") as f:
            setters = {p["name"]: p for p in json.load(f)}
        for dt in ("Liste des Dettes client", "Liste Dettes"):
            ps = setters["%s-type-options" % dt]
            self.assertEqual(ps["property"], "options")
            self.assertEqual(ps["value"].split("\n"),
                             ["Espèces", "Chèque", "Virement", "Traite bancaire", "Carte de crédit"])

    def test_le_dialogue_offre_les_nouveaux_modes(self):
        with open(DIALOGUE, encoding="utf-8") as f:
            js = f.read()
        bloc = js[js.index("function rcj_encaissement_dettes"):][:1200]
        self.assertIn('"Carte de crédit", "Virement"', bloc)
        self.assertIn('const PAPIER = ["Chèque", "Traite bancaire"]', bloc)


class TestDispenseDePhotoDettes(TestModesCarteEtVirement):
    """Le code de dispense, vérifié en amont, lève l'obligation de photo du chèque / de la traite."""

    def test_avec_dispense_le_cheque_passe_sans_photo(self):
        lignes = CED._valider_paiements(
            [{"mode": "Chèque", "montant": 10, "n_piece": "1234567", "banque": "BIAT"}],
            dispense=True)
        self.assertEqual(lignes[0]["numero"], "1234567")

    def test_la_dispense_ne_leve_pas_la_banque(self):
        with self.assertRaises(Refus):
            CED._valider_paiements([{"mode": "Chèque", "montant": 10, "n_piece": "1234567"}],
                                   dispense=True)

    def test_le_dialogue_envoie_le_code(self):
        with open(DIALOGUE, encoding="utf-8") as f:
            js = f.read()
        appel = js[js.index('method: API + ".encaisser"'):][:700]
        self.assertIn("code_sans_photo: v.code_sans_photo", appel)


class TestPiecesDuTechnicien(unittest.TestCase):
    def test_suivi_branche_uniquement_sur_les_insertions_du_lot(self):
        from customization_app import hooks

        chemin = hooks.doc_events["Payment Entry"]["after_insert"]
        self.assertEqual(chemin, CED.__name__ + ".paiement_insere")
        # Hors soumission mobile le hook ne lit aucun champ du paiement.
        CED.paiement_insere(None)

    def test_modes_comptes_et_references_du_script(self):
        """Exécuter les boucles réelles de création, sans les écritures sur les commandes."""
        script = _script()
        debut = script.index("    for cust in liste_CHQ:")
        fin = script.index("    for cust in Payement_Proportion_per_order:", debut)
        pieces = []

        def nouvelle_piece(doctype):
            self.assertEqual(doctype, "Payment Entry")
            pe = frappe._dict(submit=lambda: pieces.append(pe))
            return pe

        jour = "2026-12-30"
        papiers = [dict(N="0012", Bank="", Val=10, Date=jour), dict(N="00001", Bank="B", Val=5, Date=jour)]
        cheque = dict(N="0000001", Bank="B", Val=15, Date=jour)
        exec(dedent(script[debut:fin]), dict(
            frappe=frappe._dict(new_doc=nouvelle_piece), doc=frappe._dict(name="ENC"),
            liste_CHQ={"C": [cheque]}, Liste_Traite={"C": papiers}, Liste_Vir={}, Liste_Carte={},
            Liste_Esp={"C": 20}, Liste_Esp_Date={"C": jour},
            Payement_Proportion_per_order={"C": {"CHQ": {}, "Cash": {}, "TR": {}}}))
        self.assertEqual(len(pieces), 4)
        for pe, mode, ligne in zip(pieces, ["Chèque", "Traite bancaire", "Traite bancaire", "Espèces"],
                                   [cheque, *papiers, dict(Val=20)]):
            self.assertEqual((pe.party, pe.posting_date, pe.payment_type), ("C", jour, "Receive"))
            self.assertEqual((pe.mode_of_payment, pe.paid_to), CED.RECEPTIONS[mode])
            self.assertEqual((pe.paid_amount, pe.received_amount), (ligne["Val"], ligne["Val"]))
            ref = CED._reference_papier(dict(numero=ligne["N"], banque=ligne["Bank"])) if "N" in ligne else "ENC"
            self.assertEqual(pe.reference_no, ref)


class TestDroitsDeLaCaisse(unittest.TestCase):
    """22/10/2026 : Jamel Aloui (Sales Manager + Sales User) refusé — « Pas de permission pour
    Encaissement Paiement ». Le DocType est réservé à la comptabilité ; à la caisse, le droit
    est le contrôle d'entrée `ROLES`, pas les permissions du DocType."""

    def test_les_roles_des_caissiers_passent_le_controle_d_entree(self):
        self.assertTrue({"Sales Manager", "Sales User"} <= set(CED.ROLES))

    def test_le_partenaire_n_encaisse_pas_de_dettes(self):
        """Décision utilisateur 22/10/2026 : Economiq Aqua Solutions (rôle Partenaire seul) ne doit
        pas encaisser de dettes à la caisse ; tous les autres employés, oui."""
        self.assertNotIn("Partenaire", CED.ROLES)

    def test_la_validation_ne_depend_pas_du_droit_sur_le_doctype(self):
        vu = {}

        class Doc:
            flags = frappe._dict()

            def submit(self):
                vu["ignore_permissions"] = self.flags.ignore_permissions

        CED._soumettre(Doc())
        self.assertTrue(vu["ignore_permissions"])

    def test_la_creation_ne_depend_pas_du_droit_sur_le_doctype(self):
        source = inspect.getsource(CED.encaisser)
        self.assertIn("doc.insert(ignore_permissions=True)", source)
        self.assertNotIn("doc.insert()", source)
