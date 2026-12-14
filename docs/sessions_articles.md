# Sessions Articles : copie DEV, revue et publication

Cette extension ajoute au MCP Articles un espace de travail isolé par session. Elle est **désactivée par défaut** : le connecteur existant conserve son fonctionnement tant que `articles_sessions.enabled` n'est pas activé.

## Parcours utilisateur

1. ChatGPT appelle `ouvrir_session_articles` une fois par travail. Une clé `demande` permet de reprendre le même appel sans créer deux copies.
2. Le worker crée une nouvelle base MariaDB et copie les fichiers de la source à cet instant. L'état passe de `Preparation` à `Ouverte`. La date de copie et le nom de la source restent visibles.
3. Les outils métier exigent l'identifiant `session`. Le renommage du code, les champs, tables, prix et promotions restent dans cette copie. Le lien « Ouvrir la copie ERPNext » donne accès au Desk avec les droits de l'utilisateur copiés depuis la source.
4. `preparer_revue_articles` fige les écritures. La page `/sessions-articles` affiche les changements avant/après et les renommages. Une carte MCP Apps fournit également l'état et les liens dans les hôtes compatibles.
5. Un compte ERPNext humain avec le rôle `System Manager` valide l'empreinte exacte du lot depuis la page de revue. Les comptes techniques du connecteur ne peuvent pas approuver ; aucun outil MCP d'approbation n'est exposé.
6. `publier_session_articles` applique uniquement ce lot, par les méthodes natives ERPNext et avec les permissions du validateur. La base de production n'est jamais remplacée par la copie.

Un travail réutilise sa session pour tous ses appels. Un nouveau travail ouvre une nouvelle copie ; il ne faut pas créer une copie pour chaque lecture d'article.

## Choisir les changements à publier

Dans une session ouverte, `voir_changements_session` renvoie un identifiant par champ modifié, ligne enfant, création, pièce jointe ou renommage. `retirer_changement_session(session, changement)` rétablit la valeur de départ dans la copie. Si l’identifiant est périmé, relire la liste. Une correction de valeur utilise l’outil métier habituel dans la même session.

« Préparer la revue » gèle la copie. Sur `/sessions-articles`, les cases **Garder** sont cochées au départ. Décocher les changements à écarter, puis cliquer sur **Enregistrer la sélection**. Un tarif, un ensemble ou une pièce jointe qui dépend d’un nouvel article exige de conserver également sa création. Le message indique quelle dépendance garder ou écarter. Une modification de l’ordre des lignes d’une table apparaît sur sa propre ligne.

L’écran donne l’avant et l’après. Pour changer une valeur, choisir **Reprendre les modifications**, la corriger par chat et préparer une nouvelle revue. Le validateur humain approuve l’empreinte des opérations et fichiers retenus. Le reçu liste les changements écartés dans `ecartes`. Ils restent consultables sur la page après publication.

## Annuler une publication

Depuis la session publiée, **Préparer l’annulation** ouvre une nouvelle revue. Un compte humain `System Manager` peut aussi la préparer par `preparer_annulation_publication(session)`. La préparation compare le catalogue au reçu d’origine et affiche l’avant et l’après. La validation se fait sur la page avec le même rôle. La source conserve les deux reçus. Une reprise retrouve le même lot inverse.

Les champs et les lignes retrouvent les valeurs constatées sur la source avant la publication. Les renommages s’inversent. Un document créé est désactivé si son type le permet, y compris via `Price List.enabled` ou `Pricing Rule.disable`. Pour les autres types, la suppression exige l’absence de référence. Les liens statiques, dynamiques, pièces jointes et champs de type Attach sont contrôlés. Le commentaire de traçabilité créé par la publication est identifié dans son reçu. Une référence bloquante figure sous **Suppression bloquée** et dans `obstacles`. Le responsable peut alors décider de valider les autres lignes ou d’abandonner.

À la préparation, à la validation et à la publication, une divergence sur un document du reçu bloque l’annulation entière, même si elle porte sur un autre champ. Le contrôle utilise l’identité et les données transférables de la fiche, et l’empreinte du contenu des pièces jointes locales. Un reçu historique qui ne contient que les compteurs du lot entraîne un refus explicite. Une publication incertaine se reprend avec l’identifiant du lot inverse et la même empreinte.

## Garanties et périmètre

- Contrôle des droits sur chaque session, partage explicite, lien navigateur temporaire à usage unique.
- Copie SQL transactionnelle fraîche, base dédiée, fichiers indépendants (reflinks si disponibles, jamais de hardlinks).
- Scheduler et intégrations de la copie neutralisés : sessions et jetons copiés supprimés, secrets d'intégration effacés, comptes API désactivés, e-mails, webhooks et WooCommerce désactivés. Les appels `requests` sortants sont bloqués, sauf téléchargement d'image par l'outil prévu.
- Gel côté MCP et côté sauvegarde native dans le Desk. Toute reprise annule l'approbation précédente.
- Comparaison entre la copie initiale, le lot proposé et la source actuelle. Un changement concurrent sur le même champ ou la même table enfant bloque le lot ; un changement indépendant reste conservé. Une fiche supprimée puis recréée est aussi détectée.
- Contrôle du schéma, des collisions de noms, des identités des fiches et des empreintes des fichiers.
- Transaction unique pour les documents et le reçu de publication. Nettoyage des nouveaux fichiers en cas d'échec. Les hooks qui tentent un commit intermédiaire sont refusés. Les hooks WooCommerce inspectés programment leurs synchronisations après commit.
- Reçu persistant : une réponse perdue peut être reprise sans réappliquer le lot. Tant que le résultat cible est incertain, l'état reste `Publication` et la copie ne peut pas être rouverte ou abandonnée.

Documents transférables : `Item`, `Item Price`, `Pricing Rule`, `Product Bundle`, `UOM`, `Brand`, `Item Group`, `Item Attribute`, `Price List`, et nouvelles pièces jointes `File` attachées aux articles. Les nouveaux documents sont ordonnés selon leurs dépendances.

Dans une publication ordinaire, les suppressions, fusions, modifications de schéma/Custom Fields et déplacements de pièces jointes existantes sont exclus. Les stocks, factures, règlements et écritures comptables ne sont pas publiés. Les autres outils de médias/documents du catalogue DEV ne sont pas intégrés à ces lots. Les références de fichiers doivent être des URL locales explicites ; les images uniquement enfouies dans du HTML ne sont pas découvertes automatiquement.

La copie contient les données réelles de la source et reste destinée à des utilisateurs internes autorisés. L'isolation porte sur la base et les fichiers du site : ce n'est pas un conteneur dédié ni une frontière de sécurité contre du code serveur malveillant. Les applications et leurs versions doivent être identiques entre source et copies. Pour l'isolation réseau complète, appliquer aussi une politique réseau au déploiement.

## Déploiement et configuration

Le provisionneur et le processus de publication utilisent le Python du bench et des chemins locaux. Le déploiement recommandé place le coordinateur et les copies dans le bench de la source. `source_bench` permet un autre bench accessible par le système de fichiers ; ce paramètre ne lance pas de commande SSH et ne rend pas un serveur distant accessible automatiquement.

Prérequis : worker Frappe `long`, Redis, clients `mariadb` et `mariadb-dump`, `cp --reflink=auto`, `du`, droits locaux de création de sites, et compte MariaDB de provisionnement. Ce dernier doit pouvoir créer des bases/utilisateurs et importer la copie. Le dump utilise les identifiants de lecture de la source.

Installer les trois DocTypes sur le coordinateur et la source **avant** d'ouvrir une copie : `Session Articles MCP`, `Publication Articles MCP`, `Renommage Session Articles`. Utiliser le processus habituel de migration du dépôt après revue de ses autres patches. Pour une recette limitée, les trois schémas peuvent être synchronisés via `frappe.reload_doc('customize_erpnext', 'doctype', ...)` avec les noms de dossiers correspondants. Le transfert de fichiers utilise le support `File.flags.copy_from_existing_file` présent dans ce bench ; déployer également cette version de Frappe sur la cible si elle en diffère.

Exemple à adapter dans le `site_config.json` du coordinateur :

```json
{
  "articles_sessions": {
    "enabled": true,
    "source_site": "aquaworldservicing.opssync.pro",
    "source_label": "Production Aqua World",
    "db_admin_file": "/chemin/prive/articles-db-admin.json",
    "site_suffix": ".sessions.exemple.fr",
    "url_template": "https://{site}",
    "max_sessions_per_user": 3,
    "minimum_free_bytes": 42949672960
  }
}
```

Sur la source, activer séparément `"articles_sessions_publication_enabled": true`. Si source et coordinateur sont le même site, les deux paramètres sont dans le même fichier.

Le fichier `db_admin_file` doit appartenir au compte du worker et avoir les permissions `0600` :

```json
{"host": "mariadb", "port": 3306, "user": "provisionneur", "password": "SECRET_HORS_DEPOT"}
```

Ne pas stocker ce fichier dans Git, dans les arguments MCP ni dans les journaux. Les fichiers SQL temporaires et les fichiers client MariaDB sont privés et supprimés après l'import.

Configurer DNS, HTTPS et le proxy pour les noms `articles-as-<identifiant>.sessions.exemple.fr`. Le proxy doit sélectionner le site Frappe correspondant à l'hôte ; une configuration qui force toujours `mysite.localhost` ne convient pas. Les fichiers publics doivent être servis par un processus autorisé à parcourir les dossiers privés des nouveaux sites ; ne pas rendre les sauvegardes ou `site_config.json` publics. Vérifier aussi les URL de callback et les sockets ERPNext avec ce routage.

Le MCP Articles conserve son endpoint `customization_app.mcp_articles.serveur`. Les clés techniques existantes fonctionnent, mais une clé partagée ne distingue pas plusieurs personnes. Pour un suivi individuel, utiliser des identités ERPNext distinctes. Le mode sessions accepte l'authentification ERPNext native d'un utilisateur connecté. Le connecteur n'implémente pas un nouveau fournisseur OAuth.

Le bundle de carte est livré dans `sessions_articles/session_widget.html`. Pour le reconstruire :

```sh
cd customization_app/sessions_articles/ui
npm ci --ignore-scripts
npm run build
```

Construire/servir les assets Frappe et redémarrer web/worker selon la procédure du serveur, puis rafraîchir la liste d'outils du connecteur ChatGPT. La page de revue fonctionne indépendamment du support de la carte embarquée.

## Exploitation

La préparation est asynchrone et peut durer plusieurs minutes. Une copie complète consomme une base et des fichiers par session. Un contrôle estime l'espace nécessaire avant la copie ; il ne remplace pas la surveillance du volume MariaDB, notamment s'il est distant. Le quota par utilisateur limite les sessions actives. Éviter de multiplier les préparations simultanées sur une petite machine.

Les copies publiées ou abandonnées sont conservées pour inspection ; **la purge automatique n'est pas implémentée**. Prévoir une rétention et une suppression administrative des sites de copie et de leurs bases, en conservant les sessions et reçus sur le coordinateur/source. Ne supprimer aucune copie en état `Preparation`, `Ouverte`, `En revue`, `Approuvee` ou `Publication`. Une préparation interrompue peut laisser une copie partielle : la fermer puis la faire nettoyer par l'administrateur avant de recommencer.

Après une coupure de worker en état `Publication`, relancer le même outil avec la même empreinte, ou utiliser la fonction administrative `customization_app.sessions_articles.worker.recuperer_publications`. Le reçu source résout une publication déjà commise. En cas de conflit explicite avec la production, repartir d'une copie fraîche pour reprendre les changements concernés ; cette version ne propose pas de rebase automatique.

Les synchronisations externes après commit ont leur propre suivi : le reçu confirme la publication ERPNext, pas la réussite ultérieure de chaque appel WooCommerce. Ne jamais désactiver le mode sessions pour résoudre une publication incertaine : contrôler son reçu d'abord. Hors sessions et hors combiné DEV, le connecteur Articles annonce la version historique 1.0.0 et reconnaît les 23 outils de `17c9c96`, avec leurs schémas historiques. Les outils étendus en direct exigent les deux réglages du combiné DEV. Avec les sessions actives, les outils métier exigent `session`. Les deux outils de définition de Custom Fields indiquent qu’une migration de schéma distincte est requise.

## Recette effectuée sur DEV

Les tests n'utilisent pas la production. Le contrôle complet `tests/check_sessions_articles_dev.py` crée une vraie copie MariaDB + fichiers de `mysite.localhost`, vérifie l'édition et le renommage isolés, le gel, le refus d'approbation technique, la validation humaine, le conflit sans écriture partielle, la conservation d'un champ indépendant et la reprise via reçu.

`tests/check_publication_articles_dev.py` injecte une panne au milieu d'un lot puis vérifie sa reprise : nouvel article, prix, pièce jointe, annulation des fichiers en cas d'échec et absence de double publication. Les fixtures source sont nettoyées.

`tests/test_sessions_articles.py` couvre aussi les tables enfants concurrentes, collisions, schémas incompatibles, identité d'une fiche recréée, chaînes de renommage, absence de repli direct et état incertain après une réponse perdue.

`tests/check_sessions_articles_ui_dev.py` vérifie le portail réel et les échanges de la carte avec un hôte MCP Apps local dans Chromium. Une vérification dans le ChatGPT effectivement connecté reste nécessaire après déploiement et rafraîchissement du connecteur.

## Corriger l’unité de stock avec ses mouvements

Dans une session ouverte et dédiée à un article, appeler `preparer_changement_unite(session, article, nouvelle_unite, facteur, motif)`. Le facteur indique combien d’anciennes unités forment une nouvelle unité. Pour passer de « 100 Gram » à « Kg », saisir 10. En cas de refus, la copie reste à son état de départ. Après une préparation réussie, répéter la même demande retrouve son aperçu. Pour corriger le facteur par le chat, reprendre la session, lire l’identifiant avec `voir_changements_session`, retirer le changement entier avec `retirer_changement_session`, puis préparer la nouvelle conversion.

Appeler `preparer_revue_articles` et ouvrir le lien de revue. Le bloc **Changement d’unité** présente le motif, le stock et son coût par entrepôt, la valeur conservée, les tarifs, le nombre de lignes par type et les données à vérifier. Les quantités en cartons gardent leur unité commerciale. Leur équivalent en stock et leur facteur changent. La correction forme un seul lot à valider par un System Manager humain.

La source verrouille l’article, les lignes et les plages de recherche des mouvements. Elle recalcule le lot avec ses propres données, vérifie son empreinte et contrôle les valeurs enregistrées. Les numéros des pièces, les montants des lignes, les totaux monétaires et les écritures GL sont conservés. Une transaction inscrit la correction, les commentaires et le reçu. En cas de conflit, préparer une nouvelle copie de la source. Pour annuler, ouvrir la publication et choisir **Préparer l’annulation**. La nouvelle revue montre le sens inverse. Le reçu permet de rétablir aussi les lignes qui étaient déjà en kg et de retirer une unité ajoutée à la fiche.

Les articles suivis par lot ou numéro de série, les modèles, les variantes et les conversions qui exigeraient un arrondi sont refusés. Une règle de prix dont le seuil est partagé avec d’autres articles exige une décision sur ce seuil. Les nomenclatures et ordres où l’article est lui-même le produit fabriqué demandent une vérification des quantités de fabrication. Les lignes de composants ayant `item_code` et `stock_uom` font partie de la conversion.

L’aperçu inclut les quantités de pilotage du stock, de stock cible, des modèles de transformation et les unités explicites des modèles de BL virtuels. Il signale les quantités dont le sens dépend d’une autre application, notamment les comptages par zone, cartons d’import, échanges Aramex, quantités de sourcing, liens du catalogue et fiches tarifaires de ristourne. Pour un article synchronisé avec WooCommerce, il signale le changement d’échelle du prix et du stock.
