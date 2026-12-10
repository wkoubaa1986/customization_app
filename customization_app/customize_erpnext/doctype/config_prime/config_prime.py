"""Config Prime — taux (ventes, main-d'œuvre), mode de calcul par employé, et depuis le 07/12/2026
les nouvelles règles des ventes : taux « nouveau client pro », retours déduits, partage avec le vendeur du
client, et le barème de prime annuelle affecté à chaque employé (doctype « Bareme Prime Annuelle »).

Lue par customization_app.rapport_prime. Un employé absent de la table est en
mode « Ventes » ; « Exclu » le retire du rapport.
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt


class ConfigPrime(Document):
    def on_update(self):
        from customization_app.badges_client import apres_changement_profils

        apres_changement_profils(self)

    def validate(self):
        for champ in ("taux_vente", "taux_main_oeuvre", "taux_nouveau_client", "part_traite", "part_affecte"):
            if flt(self.get(champ)) < 0 or flt(self.get(champ)) > 100:
                frappe.throw(_("Le taux {0} doit être entre 0 et 100 %.").format(_(self.meta.get_label(champ))))
        if flt(self.get("part_traite")) + flt(self.get("part_affecte")) > 100:
            # Permis (c'est son choix), mais dit : la vente partagée coûte alors plus qu'une vente normale.
            frappe.msgprint(_("Client affecté à un autre vendeur : les deux parts font plus de 100 % de la commande ; "
                              "une vente partagée rapportera plus de prime qu'une vente normale."),
                            indicator="orange", alert=True)
        vus = set()
        for l in self.employes or []:
            if l.employee in vus:
                frappe.throw(_("L'employé {0} apparaît deux fois.").format(l.employee_name or l.employee))
            vus.add(l.employee)
        modes = {l.employee: l.mode for l in self.employes or []}
        sans_ventes = set()
        affectes = set()
        for p in self.paliers or []:
            nom = p.employee_name or p.employee
            if not 2023 <= cint(p.annee) <= 2100:
                frappe.throw(_("Barème de {0} : indiquez l'année à partir de laquelle il vaut (par exemple 2026).").format(nom))
            if (p.employee, cint(p.annee)) in affectes:
                frappe.throw(_("{0} a deux barèmes pour {1} : gardez-en un seul.").format(nom, cint(p.annee)))
            affectes.add((p.employee, cint(p.annee)))
            mode = modes.get(p.employee, "Ventes")
            if mode not in ("Ventes", "Ventes + Main d'œuvre", "Stock & achats", "Relation client"):
                sans_ventes.add(nom)
        self._valider_construction()
        self._valider_paliers_ecarts_stock()
        for champ in ("appels_min", "rdv_tenus_min", "recontact_min"):
            if not 0 <= flt(self.get(champ)) <= 100:
                frappe.throw(_("Le taux {0} doit être entre 0 et 100 %.").format(self.meta.get_label(champ)))
        self._valider_techniciens()
        self._valider_suivi_des_paiements()
        if sans_ventes:
            # La prime annuelle se calcule sur les ventes : sans ventes comptées, ce barème ne donnera rien.
            frappe.msgprint(_("Prime annuelle : {0} n'a pas de prime calculée sur les ventes (voir « Mode par employé ») ; "
                              "son barème restera sans effet.").format(", ".join(sorted(sans_ventes))),
                            indicator="orange", alert=True)

    def _valider_paliers_ecarts_stock(self):
        from customization_app.precision_stock import verifier_justifications
        verifier_justifications(self)
        grilles, indicateurs = {}, {}
        for ligne in self.get("paliers_ecarts_stock") or []:
            if cint(ligne.annee) and not 2023 <= cint(ligne.annee) <= 2100:
                frappe.throw(_("Barème de stock, ligne {0} : vérifiez l’année de départ.").format(ligne.idx))
            if ligne.seuil is None or ligne.montant is None:
                frappe.throw(_("Barème de stock, ligne {0} : renseignez le seuil et le montant.").format(ligne.idx))
            cle = (ligne.employee, cint(ligne.annee))
            if indicateurs.setdefault(cle, ligne.indicateur) != ligne.indicateur:
                frappe.throw(_("Tous les seuils du même barème doivent utiliser le même indicateur."))
            grille = grilles.setdefault(cle, {})
            seuil, montant = flt(ligne.seuil, 3), flt(ligne.montant, 3)
            if seuil < 0 or montant < 0 or seuil in grille:
                frappe.throw(_("Barème de stock, ligne {0} : seuil en double ou valeur négative.").format(ligne.idx))
            grille[seuil] = montant
        for grille in grilles.values():
            montants = [grille[seuil] for seuil in sorted(grille)]
            if montants != sorted(montants, reverse=True):
                frappe.throw(_("La prime de stock doit rester stable ou diminuer quand le taux d’écart augmente."))

    def _valider_construction(self):
        """Prime de construction : une machine = un groupe OU un article ; un pourcentage raisonnable."""
        vues = set()
        for l in self.get("machines_construites") or []:
            if bool(l.item_group) == bool(l.item_code):
                frappe.throw(_("Machines construites, ligne {0} : choisissez un groupe d'articles OU un article précis.").format(l.idx))
            if l.item_code:
                # Un article précis n'a pas de condition : il est pris tel quel.
                l.debit_min = l.debit_max = l.nom_contient = None
            if flt(l.get("debit_min")) < 0 or flt(l.get("debit_max")) < 0 or (
                    flt(l.get("debit_min")) and flt(l.get("debit_max")) and flt(l.debit_min) > flt(l.debit_max)):
                frappe.throw(_("Machines construites, ligne {0} : le débit « à partir de » doit être plus petit que « jusqu’à ».")
                             .format(l.idx))
            l.nom_contient = (l.get("nom_contient") or "").strip() or None
            conditions = {"debit_min": flt(l.get("debit_min")) or None, "debit_max": flt(l.get("debit_max")) or None,
                          "contient": l.nom_contient}
            from customization_app.rapport_prime import texte_conditions
            l.conditions = texte_conditions(conditions) or None
            cle = (("article", l.item_code) if l.item_code
                   else ("groupe", l.item_group, conditions["debit_min"], conditions["debit_max"],
                         (l.nom_contient or "").lower()))
            if cle in vues:
                frappe.throw(_("Machines construites : {0} apparaît deux fois{1}.").format(
                    l.item_code or l.item_group, _(" avec les mêmes conditions") if l.conditions else ""))
            vues.add(cle)
            # Photos de fin de construction : une par ligne, sans lignes vides.
            l.photos = "\n".join(p.strip() for p in (l.get("photos") or "").splitlines() if p.strip()) or None
            delais = [cint(l.get(c)) for c in ("jours_100", "jours_50", "jours_20")]
            if min(delais) < 0 or [x for x in delais if x] != sorted(x for x in delais if x):
                frappe.throw(_("Machines construites, {0} : les délais doivent aller en augmentant (par exemple 4, 7, 14 jours).")
                             .format(l.item_code or l.item_group))
            # Colonne « 0% après » : le dernier délai rempli, écrit en clair (aucun délai = pas de dégression).
            l.au_dela = _("{0} j").format(max(delais)) if max(delais) > 0 else _("jamais")
        total = 0.0
        for l in self.get("construction_employes") or []:
            if flt(l.taux) < 0 or flt(l.taux) > 100:
                frappe.throw(_("Prime de construction de {0} : le pourcentage doit être entre 0 et 100 %.").format(l.employee_name or l.employee))
            total += flt(l.taux)
        if total > 15:
            # Permis (c'est son choix), mais dit : ces pourcentages s'additionnent sur chaque machine.
            frappe.msgprint(_("Prime de construction : les pourcentages de la liste font {0} % du coût de chaque machine.").format(flt(total, 2)),
                            indicator="orange", alert=True)
        if (self.get("construction_employes") or []) and not self.get("date_construction"):
            frappe.msgprint(_("Prime de construction : sans date de départ, elle ne sera pas calculée."), indicator="orange", alert=True)
        if flt(self.get("construction_prix_public")) < 0 or flt(self.get("construction_prix_public")) > 100:
            frappe.throw(_("Machine sans coût enregistré : le pourcentage du prix public doit être entre 0 et 100 %."))
        # Machines retirées à la main : une ligne par machine d'un bon de livraison, la raison écrite, qui et quand.
        vues = set()
        for l in self.get("machines_retirees") or []:
            if (l.bl, l.item_code) in vues:
                frappe.throw(_("Machines retirées : {0} du bon {1} apparaît deux fois.").format(l.item_code, l.bl))
            vues.add((l.bl, l.item_code))
            if not (l.remarque or "").strip():
                frappe.throw(_("Machines retirées, ligne {0} : écrivez pourquoi.").format(l.idx))
            if not l.retire_par:
                l.retire_par = frappe.utils.get_fullname(frappe.session.user)
            if not l.retire_le:
                l.retire_le = frappe.utils.nowdate()

    def _valider_techniciens(self):
        """Prime d'intervention (08/12/2026) : des nombres positifs, une grille d'avis lisible, une raison écrite pour
        chaque intervention qui garde sa prime malgré une réparation."""
        for champ in ("cadence_seuil", "jours_retour", "avis_min_reponses"):
            if cint(self.get(champ)) < 0:
                frappe.throw(_("Techniciens : « {0} » ne peut pas être négatif.").format(_(self.meta.get_label(champ))))
        if flt(self.get("cadence_montant")) < 0:
            frappe.throw(_("Techniciens : le bonus par intervention ne peut pas être négatif."))
        seuils = set()
        for l in self.get("coefficients_avis") or []:
            if flt(l.contents_min) < 0 or flt(l.contents_min) > 100:
                frappe.throw(_("Coefficient des avis, ligne {0} : la part de clients contents va de 0 à 100 %.").format(l.idx))
            if flt(l.contents_min) in seuils:
                frappe.throw(_("Coefficient des avis : {0} % apparaît deux fois.").format(flt(l.contents_min)))
            seuils.add(flt(l.contents_min))
            if flt(l.coefficient) < 0 or flt(l.coefficient) > 3:
                frappe.throw(_("Coefficient des avis, ligne {0} : un coefficient va de 0 à 3 (1 = prime inchangée).").format(l.idx))
        vues = set()
        for l in self.get("retours_comptes") or []:
            if l.commande in vues:
                frappe.throw(_("Interventions comptées quand même : {0} apparaît deux fois.").format(l.commande))
            vues.add(l.commande)
            if not (l.remarque or "").strip():
                frappe.throw(_("Interventions comptées quand même, ligne {0} : écrivez pourquoi.").format(l.idx))
            if not l.compte_par:
                l.compte_par = frappe.utils.get_fullname(frappe.session.user)
            if not l.compte_le:
                l.compte_le = frappe.utils.nowdate()

    def _valider_suivi_des_paiements(self):
        """Qui relance les dettes : un vendeur ne peut être confié qu'à une personne."""
        vus = set()
        for l in self.get("paiements_renvois") or []:
            if l.sales_person in vus:
                frappe.throw(_("Suivi des paiements : les clients de {0} sont confiés deux fois.").format(l.sales_person))
            vus.add(l.sales_person)
        if cint(self.get("jours_relance")) < 0:
            frappe.throw(_("Suivi des paiements : le rythme des relances ne peut pas être négatif."))
        from customization_app.profils_paiement import PROFILS, verifier_client_mensuel

        # Politique de paiement : une seule ligne par groupe de clients, une seule ligne « tous les autres ».
        groupes = set()
        for l in self.get("politique_paiement") or []:
            cle = l.customer_group or ""
            if cle in groupes:
                frappe.throw(_("Politique de paiement : {0} figure deux fois.").format(l.customer_group or _("la ligne sans groupe (tous les autres)")))
            groupes.add(cle)
            if cint(l.jours_dette) < 0 or cint(l.jours_echeance) < 0:
                frappe.throw(_("Politique de paiement : un délai ne peut pas être négatif."))
            if PROFILS.get(l.get("profil_paiement"), {}).get("mensuel"):
                frappe.throw(_("Le profil sur facture mensuelle doit être affecté à un client."))
            if not l.get("profil_paiement") and cint(l.jours_echeance) and cint(l.jours_echeance) < cint(l.jours_dette):
                frappe.throw(_("Politique de paiement ({0}) : le délai d'entrée en banque du chèque / de la traite ne peut pas être plus court que la dette acceptée.").format(l.customer_group or _("tous les autres")))
        # Accords de paiement : un seul par client.
        clients = set()
        for l in self.get("accords_paiement") or []:
            if l.customer in clients:
                frappe.throw(_("Accords de paiement : {0} figure deux fois.").format(l.customer))
            clients.add(l.customer)
            if cint(l.jours_dette) < 0 or cint(l.jours_echeance) < 0:
                frappe.throw(_("Accords de paiement : un délai ne peut pas être négatif."))
            verifier_client_mensuel(PROFILS.get(l.get("profil_paiement"), {}), l.customer)
            if not l.get("profil_paiement") and cint(l.jours_echeance) and cint(l.jours_echeance) < cint(l.jours_dette):
                frappe.throw(_("Accord de paiement ({0}) : le délai d'entrée en banque du chèque / de la traite ne peut pas être plus court que la dette acceptée.").format(l.customer))
            if not l.accorde_par:
                l.accorde_par = frappe.utils.get_fullname(frappe.session.user)
            if not l.accorde_le:
                l.accorde_le = frappe.utils.nowdate()
