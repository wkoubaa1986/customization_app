"""Barème de la prime annuelle de Salma (« Relation client »), décidé par la direction le 09/12/2026, à partir de 2027.

Base : CA HT livré des entretiens / réparations (en entier) et des commandes qu'elle crée (sans main-d'œuvre ni
livraison), jamais une commande déjà dans la prime de vente d'un vendeur (prime_relation_client.base_annuelle) —
environ 130 000 DT par an au rythme d'octobre–novembre 2026. Tranches (ses décisions : « le palier commence à
100 000 et elle obtient 1 200 pour 200 000 gérés », « plusieurs paliers de 1 % d'augmentation », « de 180 000 à
250 000 2 %, au-dessus 3 %, sur le HT ») : rien jusqu'à 100 000, 1 % jusqu'à 180 000, 2 % jusqu'à 250 000, 3 %
au-delà ; chaque taux sur la seule part de la base HT dans sa tranche (800 DT à 180 000, 1 200 DT à 200 000,
2 200 DT à 250 000).

Idempotent : le barème n'est créé que s'il manque ; l'affectation n'est ajoutée que si elle n'a aucun barème pour
2027. La ligne est écrite seule (sans réenregistrer Config Prime et ses contrôles).
"""
import frappe
from frappe.utils import cint

EMPLOYEE = "HR-EMP-00011"
NOM = "Salma Ben Saïd"
ANNEE = 2027
TITRE = "Salma 2027 (dès 100000)"
TRANCHES = [(0, 100000, 0.0), (100000, 180000, 1.0), (180000, 250000, 2.0), (250000, None, 3.0)]


def execute():
    if frappe.db.get_value("Employee", EMPLOYEE, "employee_name") != NOM:
        return
    if not frappe.db.exists("DocType", "Bareme Prime Annuelle"):
        return
    if not frappe.db.exists("Bareme Prime Annuelle", TITRE):
        bareme = frappe.new_doc("Bareme Prime Annuelle")
        bareme.titre = TITRE
        bareme.remarque = ("Prime annuelle de Salma (Relation client), décidée le 09/12/2026. Base : entretiens / "
                           "réparations en entier + ses commandes sans main-d'œuvre ni livraison, hors ventes des "
                           "vendeurs. Chaque taux sur la part de la base dans sa tranche.")
        for seuil, plafond, taux in TRANCHES:
            bareme.append("tranches", dict(seuil=seuil, plafond=plafond, taux=taux))
        bareme.insert(ignore_permissions=True)
    config = frappe.get_doc("Config Prime")
    if any(p.employee == EMPLOYEE and cint(p.annee) == ANNEE for p in config.paliers or []):
        return
    ligne = config.append("paliers", dict(employee=EMPLOYEE, employee_name=NOM, annee=ANNEE, bareme=TITRE))
    ligne.db_insert()
    frappe.clear_document_cache("Config Prime", "Config Prime")
