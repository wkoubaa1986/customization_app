"""Revue intercomptes, sans site, avec les gardes d'accès des deux extrémités."""
import unittest
from unittest.mock import Mock, patch

import frappe
from frappe import permissions

from customization_app import mcp_articles, mcp_dev
from customization_app.assistant_editeur_articles import ErreurEdition
from customization_app.patches import validateur_sessions_articles
from customization_app.sessions_articles import plan, publication, purge, service, worker
from customization_app.www import sessions_articles


class Validateur(unittest.TestCase):
    def setUp(self):
        self.agent = next(iter(service.TECHNIQUES - {"Guest"}))
        self.user = frappe._dict(user="employe")
        self.roles = [service.VALIDATEUR]
        self.review = dict(plan=dict(operations=[], renames=[]), files=[], source="DEV")
        self.doc = frappe._dict(name="AS-" + "a" * 24, titre="Lot", etat="En revue", revision=1,
                                owner=self.agent, membres="[]", site_session="articles-as-test.localhost",
                                site_source="DEV", review_hash=plan.review_hash(self.review),
                                review_json=plan.canonical(self.review))
        self.enterContext(patch.object(frappe.local, "session", self.user, create=True))
        self.enterContext(patch.object(frappe.local, "flags", frappe._dict(in_test=False), create=True))
        self.enterContext(patch.object(frappe.local, "response", frappe._dict(), create=True))
        self.enterContext(patch.object(frappe, "get_roles", return_value=self.roles))
        self.enterContext(patch.object(frappe, "get_doc", return_value=self.doc))
        self.enterContext(patch.object(frappe, "get_all", return_value=[self.doc.name]))
        self.db = self.enterContext(patch.object(frappe, "db", Mock()))
        self.queue = self.enterContext(patch.object(frappe, "enqueue"))
        self.enterContext(patch.object(service, "config", return_value={"url_template": "http://{site}"}))
        self.enterContext(patch.object(service, "enabled", return_value=True))
        self.enterContext(patch.object(service, "get_url", str))
        self.enterContext(patch.object(service, "now_datetime", return_value="date"))
        self.enterContext(patch.object(service, "save", side_effect=lambda doc, **kw: doc.update(kw)))
        self.rpc = self.enterContext(patch.object(service, "call_worker", return_value=self.review))

        def throw(message, exc=frappe.ValidationError):
            raise exc(message)

        self.enterContext(patch.object(frappe, "throw", side_effect=throw))

    def test_patch_rejouable_sans_attribution_ni_permissions(self):
        self.db.exists.side_effect = [False, True]
        with patch.object(frappe, "get_doc") as create:
            validateur_sessions_articles.execute()
            validateur_sessions_articles.execute()
            create.assert_called_once_with(dict(doctype="Role", role_name="Validateur Sessions Articles",
                                                is_custom=1, desk_access=0))
            create.return_value.insert.assert_called_once_with()

    def test_non_membre_role_seul_revoit_et_publie_sans_administrer(self):
        name = self.doc.name
        context = sessions_articles.get_context(frappe._dict())
        self.assertTrue(context.validateur)
        self.assertFalse(context.gestionnaire)
        ancienne = frappe._dict(self.doc, name="AS-" + "b" * 24, etat="Publiee")
        with patch.object(frappe, "get_all", return_value=[ancienne, self.doc]) as listing:
            row, archive = service.mes_sessions_articles()
            self.assertEqual((row["session"], archive["session"]), (name, ancienne.name))
            self.assertNotIn("limit_page_length", listing.call_args.kwargs)
            self.assertNotIn("filters", listing.call_args.kwargs)
        self.assertTrue(row["peut_valider"] and row["peut_reprendre"] and row["peut_abandonner"])
        self.assertTrue(row["compte_partage"])
        self.assertFalse(row["peut_partager"])
        for func, args in [(service.partager, (name, "tiers")), (purge.maintenant, (name,)),
                           (purge.orphelines, ()), (worker.recuperer_publications, ())]:
            with self.subTest(func=func), self.assertRaises(frappe.PermissionError):
                func(*args)
        self.queue.assert_not_called()
        self.rpc.return_value = {"token": "test"}
        service.ouvrir_dev(name)
        self.rpc.assert_called_once_with(self.doc, "login", user="employe")
        self.rpc.return_value = self.review
        tri = service.selectionner(name, row["review_hash"], [])
        self.assertEqual(tri["revision"], 2)
        with self.assertRaises(frappe.ValidationError):
            service.approuver(name, "ancienne-empreinte")
        approved = service.approuver(name, tri["review_hash"])
        self.assertEqual(approved["valide_par"], "employe")
        self.assertEqual(service.publier_session_articles(name, approved["review_hash"])["etat"], "Publication")
        self.queue.assert_called_once()
        self.doc.etat = "Publiee"
        self.assertNotIn("peut_purger", service.voir_session_articles(name))

    def test_humain_peut_reprendre_ou_abandonner_l_approbation_d_un_tiers(self):
        for action in (service.reprendre_session_articles, service.abandonner_session_articles):
            self.doc.update(etat="Approuvee", approved_by="tiers")
            result = action(self.doc.name)
            self.assertEqual(result["etat"], "Ouverte" if action is service.reprendre_session_articles else "Abandonnee")

    def test_item_manager_exterieur_refuse_partout_mais_partage_existant_preserve(self):
        self.roles[:] = ["Item Manager"]
        name = self.doc.name
        self.assertEqual(service.mes_sessions_articles(), [])
        for action, args in [
            (service.voir_session_articles, ()), (service.ouvrir_dev, ()), (service.selectionner, ("hash", [])),
            (service.approuver, ("hash",)), (service.publier_session_articles, ("hash",)),
            (service.reprendre_session_articles, ()), (service.abandonner_session_articles, ()),
            (service.preparer_annulation_publication, ()), (service.preparer_revue_articles, ()),
        ]:
            with self.subTest(action=action), self.assertRaises(frappe.PermissionError):
                action(name, *args)
        self.rpc.assert_not_called()
        self.queue.assert_not_called()
        self.doc.membres = '["employe"]'
        self.assertFalse(service.voir_session_articles(name)["peut_valider"])

    def test_gestionnaire_conserve_revue_partage_et_administration(self):
        self.roles[:] = ["System Manager"]
        context = sessions_articles.get_context(frappe._dict())
        self.assertTrue(context.validateur and context.gestionnaire)
        row = service.voir_session_articles(self.doc.name)
        self.assertTrue(row["peut_valider"] and row["peut_partager"])
        self.doc.etat = "Publiee"
        self.assertIn("peut_purger", service.voir_session_articles(self.doc.name))

    def test_aucun_compte_technique_meme_proprietaire_avec_role_et_cle(self):
        self.roles.extend(["Assistant Articles", "System Manager"])
        for user in service.TECHNIQUES:
            self.user.user = self.doc.owner = user
            self.assertFalse(service.can_review())
            for action, args in [(service.approuver, (self.doc.review_hash,)), (service.ouvrir_dev, ()),
                                 (service.preparer_annulation_publication, ())]:
                with self.subTest(user=user, action=action), self.assertRaises(frappe.PermissionError):
                    action(self.doc.name, *args)
            with self.assertRaises(frappe.PermissionError):
                publication._validator(user)
        self.rpc.assert_not_called()
        self.db.get_value.assert_not_called()

    def test_mcp_individuel_ne_valide_pas_et_ne_defait_pas_une_approbation(self):
        self.enterContext(patch.object(mcp_dev, "actif", return_value=True))
        for role in service.ROLES_REVUE:
            self.roles[:] = [role]
            for module, call in ((mcp_articles, mcp_articles._appeler), (mcp_dev, mcp_dev.appeler)):
                args = dict(session=self.doc.name)
                self.assertNotIn("approuver", {t["name"] for t in module.liste()})
                self.doc.etat = "En revue"
                # Même si une future route MCP exposait la fonction par erreur.
                with patch.dict(service.OUTILS, approuver=()), self.assertRaises(frappe.PermissionError):
                    service.dispatch("approuver", dict(args, empreinte=self.doc.review_hash))
                self.doc.update(etat="Approuvee", approved_by="autre")
                view = call("voir_session_articles", args)
                for key in ("peut_valider", "peut_abandonner", "peut_reprendre"):
                    self.assertFalse(view[key])
                for tool in ("reprendre_session_articles", "abandonner_session_articles"):
                    with self.assertRaises(frappe.PermissionError):
                        call(tool, args)
                self.assertTrue(service.voir_session_articles(self.doc.name)["peut_valider"])
        self.rpc.assert_not_called()

    def test_source_recontrole_le_role_et_le_compte_sans_cache(self):
        actif = frappe._dict(name="employe", enabled=1)
        with patch.object(frappe, "set_user") as login:
            for answers in ([None], [frappe._dict(actif, enabled=0)], [actif, None]):
                self.db.get_value.side_effect = answers
                with self.assertRaises(frappe.PermissionError):
                    publication._validator("employe", lock=True)
            login.assert_not_called()
            self.db.get_value.side_effect = [actif, "affectation"]
            publication._validator("employe", lock=True)
            login.assert_called_once_with("employe")
            account, role = self.db.get_value.call_args_list[-2:]
            self.assertTrue(account.kwargs["for_update"] and role.kwargs["for_update"])
            self.assertEqual(role.args[1], {"parenttype": "User", "parent": "employe",
                                             "role": ["in", ["System Manager", service.VALIDATEUR]]})

    def test_role_retire_avant_publication_sans_recu_conflit_certain(self):
        self.db.sql.return_value = [[1]]
        self.db.get_value.side_effect = [None, frappe._dict(name="employe", enabled=1), None]
        with patch.object(frappe.local, "site", "DEV", create=True), patch.object(publication, "_target_enabled"), \
                patch.object(publication, "_live") as documents, self.assertRaises(ErreurEdition) as refus:
            publication.publish(dict(session=self.doc.name, review=self.review, review_hash=self.doc.review_hash,
                                     approved_by="employe"))
        self.assertEqual(refus.exception.mcp_detail["error_code"], "PUBLICATION_CONFLICT")
        documents.assert_not_called()
        self.db.commit.assert_not_called()

    def test_post_direct_avec_cle_personnelle_conserve_la_regle_existante(self):
        # Utiliser l'authentification Frappe sans créer de clé ni joindre un site.
        from frappe import auth
        self.user.user = "Guest"
        self.db.get_value.return_value = "employe"
        with patch.object(frappe.local, "login_manager", frappe._dict(user="Guest"), create=True), \
                patch.object(frappe.local, "form_dict", frappe._dict(), create=True), \
                patch.object(auth, "get_decrypted_password", return_value="simulation"), \
                patch.object(frappe, "set_user", side_effect=lambda user: self.user.update(user=user)):
            auth.validate_api_key_secret("simulation", "simulation")
            self.assertEqual(service.approuver(self.doc.name, self.doc.review_hash)["valide_par"], "employe")

    def test_aucun_droit_hors_des_operations_de_la_revue_meme_sur_erreur(self):
        changes = dict(renames=[dict(old="A", new="B")], operations=[
            dict(doctype="Document Produit", name="V", action="create", after={"dossier": "D"}),
            dict(doctype="File", name="F", action="delete")])
        with patch.object(permissions, "has_permission", return_value=False) as native:
            with self.assertRaisesRegex(ValueError, "panne"), publication._catalogue_permissions(changes, {}):
                self.assertTrue(permissions.has_permission("Item", "write", doc="A"))
                self.assertTrue(permissions.has_permission("Dossier Produit", "write", doc="D"))
                self.assertTrue(permissions.has_permission("File", "delete", doc="F"))
                self.assertFalse(permissions.has_permission("File", "delete", doc="G"))
                self.assertFalse(permissions.has_permission("File", "write", doc="F"))
                self.assertFalse(permissions.has_permission("Item", "write", doc="A", user="tiers"))
                self.assertFalse(permissions.has_permission("User", "read", doc="U"))
                self.assertFalse(permissions.has_permission("Dossier Produit", "write", doc="autre"))
                raise ValueError("panne")
            self.assertIs(permissions.has_permission, native)
            self.assertFalse(permissions.has_permission("Item", "write", doc="A"))

    def test_champ_protege_et_photo_uniquement_sur_objet_approuve(self):
        doc = Mock(flags=frappe._dict())
        doc.meta.get_field.return_value = frappe._dict(fieldtype="Data", permlevel=2)
        doc.get_permlevel_access.return_value = []
        with self.assertRaises(frappe.PermissionError):
            publication._set_values(doc, {"champ": "test"})
        doc.flags.ignore_permissions = True
        publication._set_values(doc, {"champ": "test"})
        doc.set.assert_called_once_with("champ", "test")
        with self.assertRaisesRegex(ErreurEdition, "Champ interdit"):
            publication._set_values(doc, {"modified_by": "tiers"})
        photo = Mock(doctype="File", flags=frappe._dict())
        photo.enforce_public_file_restrictions.side_effect = frappe.PermissionError
        photo.save.side_effect = lambda: photo.enforce_public_file_restrictions()
        publication._save_approved(photo)
        photo.save.assert_called_once_with()
        with self.assertRaises(frappe.PermissionError):
            photo.save()

    def test_variantes_et_tarifs_de_la_copie_ne_sont_pas_regeneres(self):
        article = Mock(doctype="Item", flags=frappe._dict())
        article.get.return_value = 10
        prix = article.add_price
        article.insert.side_effect = lambda **kw: article.add_price("Vente")
        publication._save_approved(article, new=True, name="A")
        article.insert.assert_called_once_with(set_name="A")
        self.assertTrue(article.flags.dont_update_variants)
        prix.assert_not_called()
        self.assertIs(article.add_price, prix)
