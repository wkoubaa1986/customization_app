# Sessions Articles : copie DEV, revue et publication

Cette extension ajoute au MCP Articles un espace de travail isolé par session. Elle est **désactivée par défaut** : le connecteur existant conserve son fonctionnement tant que `articles_sessions.enabled` n'est pas activé.

## Fiches, manuels et traductions sur la source publiée

Le réglage `articles_fiches_directes` dans `site_config.json` vaut zéro par défaut. Avec `articles_sessions.enabled`,
le mettre à `1` sur le coordinateur et la source active uniquement les outils de documents listés dans
`sessions_articles/fiches.py`. Le serveur source vérifie à nouveau l’option, le catalogue, le compte actif,
le rôle et les permissions natives. Ne jamais fournir `session` à ces outils, même pour la lecture.
Le numéro de version des catalogues est 2.5.0 pour Articles avec sessions et 1.5.0 pour le combiné DEV.

Fiches, manuels et traductions exigent un article déjà publié. Avant écriture, le coordinateur examine les copies actives de la source,
y compris celles d’autres comptes, ainsi que les annulations en revue. Une modification du dossier, d’une version,
d’une pièce ou d’un article de la gamme bloque l’écriture directe. Terminer la revue citée ou retirer le changement avec accord.
Après publication, relire le dossier. Les lots de variantes peuvent lire les mêmes articles ensemble sous verrou partagé.
Une édition d’article publiée ensuite peut rendre une fiche obsolète. La relire et l’actualiser avant de la valider.

Les copies ne reçoivent plus de nouvelles écritures de fiche lorsque l’option est active. Une fiche déjà préparée
peut encore être retirée ou publiée après revue humaine. Les créations directes passent après les numéros DPR et DOC-P
déjà utilisés par les copies. Le contrôle de schéma sait reconnaître les signatures antérieures aux liens `format_fiche` et `format_manuel`.
Le champ calculable `Document Produit.empreintes_domaines` reste local, comme les champs du suivi PDF.
Une copie ouverte avant son ajout conserve sa signature. Les deux JSON de chaque fiche restent comparés.
Tout autre écart de schéma exige une vérification séparée. L’annulation contrôle les pièces et refuse de revenir
sur un article ou dossier dont une fiche plus récente dépend depuis le reçu.

### Lots de fiches sur la source

Sur le circuit direct uniquement, les quatre opérations acceptent `appliquer=0` pour simuler et `1` pour
enregistrer. Les [exemples complets, réponses et erreurs](mcp_medias_documents_dev.md#traiter-les-fiches-françaises-dune-gamme)
décrivent la sélection des domaines et des versions. Pour une gamme, lire `dossier_redaction` et
`diagnostiquer_fiche`, vérifier les images et les preuves puis suivre cet ordre.

1. `actualiser_fiche(code="AP-M", domaines=["photos"])` indique `domaines_repris` et `lignes_touchees`.
   On peut donner `document` seul pour cibler la dernière mère. Pour les changements techniques, utiliser
   `enregistrer_fiches`. Grouper les questions et utiliser `confirmer_fiche` après réponse seulement.
   Relire `apercu_fiche` et valider la mère avec `valider_fiches`, même après une modification graphique.
   Si une variante répond `mere_non_validee`, laissez ses lignes en place. Suivez `suite` vers la mère,
   validez-la puis synchronisez. En présence de `mere_en_attente`, aucun lot de variantes n’est lancé.
2. `synchroniser_variantes(code="AP-M", variantes=[])` renvoie les `classes` et les variantes `a_rediger`.
   Restreindre les domaines si nécessaire. Une mère sans version validée bloque le rattachement. Traiter les
   variantes manquantes ou à réécrire avec `enregistrer_fiches`.
3. `valider_fiches_lot(code="AP-M", toutes=1)` rend un `lot`. Lire son rapport, puis relancer avec la même
   sélection, `appliquer=1` et le `jeton_lot` reçu. Une version modifiée est refusée individuellement.
4. Si nécessaire, `regenerer_pdf_lot(documents=["F1"])` recompose le rendu sans changer le statut.
   Un PDF identique reste `inchangé`. Les deux outils acceptent aussi `code` et `variantes`, ou `documents`
   d’un même dossier. Avec `toutes=1`, seule la régénération inclut aussi la mère.
5. À chaque `lot` reçu, `suivre_lot_fiches(lot="L1")` rend `progression`, `documents`, `echecs` et `suite`.
   Le code seul retrouve le dernier lot de ce compte. Communiquer les refus et leurs motifs, les validations et
   les liens privés. Le rapport reste sur la source. Une autre session ou un autre compte ne donne aucun droit
   de lecture supplémentaire.

La migration de la source crée `Rapport Lot Fiches` dans `aquaworld_ia`. Le service utilise la file longue,
l’état et le verrou de Dossier Produit pour les traitements différés. Même en simulation, il conserve ces
métadonnées techniques. Les sessions ne transfèrent aucun rapport. En cas de conflit, reprendre après la
revue. Une sélection refusée ou un jeton périmé demandent une nouvelle simulation.

Pour le parcours de rédaction et la [recette HTTP DEV](mcp_medias_documents_dev.md), voir le guide des documents.
Les étapes ci-dessous restent applicables aux articles, prix, promotions, unités, garanties et photos d’article.

## Parcours utilisateur

Pour une recherche, une fiche, un tarif, une photo ou toute autre lecture du catalogue, omettre `session`. L’outil consulte la **Source publiée** sous les droits de l’appelant, en transaction de lecture seule. Il ne crée aucune copie. Pour voir les changements en cours, fournir l’identifiant de la copie. Le champ `environnement` indique alors **Session AS-…**, y compris dans les métadonnées des PDF. Un identifiant invalide entraîne un refus.

1. Avant toute ouverture, ChatGPT appelle `mes_sessions_articles`. Il continue dans la session ouverte du travail en cours. Si elle est en revue, il peut attendre la validation humaine ou la reprendre avec `reprendre_session_articles` pour la corriger. ChatGPT ouvre une copie avec `ouvrir_session_articles` uniquement pour une modification et en l’absence de session active. Rejouer la même clé `demande` retrouve la session initiale.
2. Le worker crée une nouvelle base MariaDB et y importe les données métier et les fichiers du catalogue. L'état passe de `Preparation` à `Ouverte`. La date de copie et le nom de la source restent visibles.
3. Les modifications soumises à revue exigent l'identifiant `session`, y compris pour un aperçu. Le renommage du code, les champs, tables, prix et promotions restent dans cette copie. Le lien « Ouvrir la copie ERPNext » donne accès au Desk avec les droits de l'utilisateur copiés depuis la source.
4. `preparer_revue_articles` fige les écritures. La page `/sessions-articles` affiche les changements avant/après et les renommages. La liste et l’état sont relus après une action, même refusée, au retour sur l’onglet et toutes les 15 secondes pendant le travail. La préparation et la publication sont suivies toutes les 6 secondes. La page conserve les cases en cours de modification si la revue est inchangée et revérifie l’état et l’empreinte avant de proposer la publication. Une carte MCP Apps fournit également l'état et les liens dans les hôtes compatibles.
5. Un compte ERPNext humain avec le rôle `Validateur Sessions Articles` ou `System Manager` valide l’empreinte exacte du lot depuis la page de revue. Les comptes techniques ne peuvent pas approuver et le MCP ne propose aucun outil d’approbation. Après validation, seul un humain autorisé peut choisir **Abandonner** ou **Reprendre les modifications** sur cette page. La reprise annule la validation et rouvre la copie. Le MCP refuse ces deux actions, même avec une connexion ERPNext individuelle.
6. `publier_session_articles` applique uniquement ce lot, par les méthodes natives ERPNext, sous l’identité du validateur et avec l’autorisation donnée pour ce lot. La base de production n'est jamais remplacée par la copie.

Par défaut, chaque utilisateur ERPNext peut avoir **une session active**. La préparation, la revue, la publication en cours, les erreurs et les lots d’annulation comptent jusqu’à publication ou abandon. Au plafond, le refus MCP `ACTIVE_SESSION_LIMIT` donne `limite` et `sessions_actives`. Chaque entrée précise l’identifiant, le titre, l’état, le lien de revue et l’action possible. Ne jamais abandonner un travail sans accord de l’utilisateur.

## Valider le travail du compte partagé

Le patch `validateur_sessions_articles` crée le rôle **Validateur Sessions Articles** sans affectation, sans DocPerm et sans ouvrir le Desk. La direction choisit les utilisateurs internes. Si la source et le coordinateur sont distincts, le compte doit être habilité sur les deux. L’ouverture du Desk de la copie exige que le compte existe dans cette copie et conserve les permissions qu’il y avait lors du provisionnement.

1. Connectez-vous à ERPNext avec votre compte personnel et ouvrez le lien de revue. Sur `/sessions-articles`, les validateurs voient toutes les sessions, les actives en premier. La mention **Compte partagé** identifie les copies des comptes techniques. Le plafond reste commun à tous les utilisateurs du même connecteur.
2. Préparez la revue si nécessaire, choisissez les changements et validez l’empreinte. Vous pouvez publier le lot, reprendre les modifications, abandonner avec l’accord de l’auteur ou préparer l’annulation après publication. Le partage reste réservé au propriétaire et au System Manager. L’inventaire, la purge et la récupération administrative restent réservés au System Manager.
3. Avant d’écrire, le processus source dédié revérifie le compte actif et le rôle sous verrou. Il applique les opérations approuvées, y compris les pièces d’un tiers, les tarifs et les champs à permission supérieure. Les contrôleurs du studio peuvent vérifier les supports et le dossier de la version. Les variantes et les tarifs issus de la copie suivent la sélection de la revue. L’enregistrement d’un article sur la cible ne relance ni la propagation automatique aux variantes ni la création automatique du tarif standard. Les validations métier, le contrôle des conflits et la transaction du reçu restent en place. Les documents, commentaires et reçus identifient le validateur. Les droits ordinaires du compte restent inchangés.

Le MCP ne peut pas approuver, même avec une identité individuelle. Le POST direct d’ERPNext accepte également l’authentification par clé API personnelle d’un validateur. Une clé de ce compte permet donc d’approuver en son nom. Les comptes techniques et Guest restent exclus.

## Choisir les changements à publier

Dans une session ouverte, `voir_changements_session` renvoie un identifiant par champ modifié, ligne enfant, création, pièce jointe ou renommage. `retirer_changement_session(session, changement)` rétablit la valeur de départ dans la copie. Si l’identifiant est périmé, relire la liste. Une correction de valeur utilise l’outil métier habituel dans la même session.

« Préparer la revue » gèle la copie. Sur `/sessions-articles`, les cases **Garder** sont cochées au départ. Décocher les changements à écarter, puis cliquer sur **Enregistrer la sélection**. Un tarif, un ensemble ou une pièce jointe qui dépend d’un nouvel article exige de conserver également sa création. Le message indique quelle dépendance garder ou écarter. Une modification de l’ordre des lignes d’une table apparaît sur sa propre ligne.

L’écran donne l’avant et l’après. Pour changer une valeur, choisir **Reprendre les modifications**, la corriger par chat et préparer une nouvelle revue. Le validateur humain approuve l’empreinte des opérations et fichiers retenus. Le reçu liste les changements écartés dans `ecartes`. Ils restent consultables sur la page après publication.

## Annuler une publication

Depuis la session publiée, **Préparer l’annulation** ouvre une nouvelle revue. Tout validateur humain peut aussi la préparer par `preparer_annulation_publication(session)`. La préparation compare le catalogue au reçu d’origine et affiche l’avant et l’après. La validation se fait sur la page avec le même rôle. La source conserve les deux reçus. Une reprise retrouve le même lot inverse.

Les champs et les lignes retrouvent les valeurs constatées sur la source avant la publication. Les renommages s’inversent. Un document créé est désactivé si son type le permet, y compris via `Price List.enabled` ou `Pricing Rule.disable`. Pour les autres types, la suppression exige l’absence de référence. Les liens statiques, dynamiques, pièces jointes et champs de type Attach sont contrôlés. Le commentaire de traçabilité créé par la publication est identifié dans son reçu. Une référence bloquante figure sous **Suppression bloquée** et dans `obstacles`. Le responsable peut alors décider de valider les autres lignes ou d’abandonner.

À la préparation, à la validation et à la publication, une divergence sur un document du reçu bloque l’annulation entière, même si elle porte sur un autre champ. Le contrôle utilise l’identité et les données transférables de la fiche, et l’empreinte du contenu des pièces jointes locales. Un reçu historique qui ne contient que les compteurs du lot entraîne un refus explicite. Une publication incertaine se reprend avec l’identifiant du lot inverse et la même empreinte.

## Garanties et périmètre

- Contrôle des droits sur chaque session, partage explicite, lien navigateur temporaire à usage unique.
- Copie SQL transactionnelle fraîche, base dédiée, fichiers indépendants sélectionnés depuis la base restaurée.
- Scheduler et intégrations de la copie neutralisés : sessions et jetons copiés supprimés, secrets d'intégration effacés, comptes API désactivés, e-mails, webhooks et WooCommerce désactivés. L’outil image dispose de son téléchargement dédié. Le worker Documents produit utilise un client HTTPS limité au fournisseur configuré.
- Gel côté MCP et côté sauvegarde native dans le Desk. Toute reprise annule l'approbation précédente.
- Comparaison entre la copie initiale, le lot proposé et la source actuelle. Un changement concurrent sur le même champ ou la même table enfant bloque le lot ; un changement indépendant reste conservé. Une fiche supprimée puis recréée est aussi détectée.
- Contrôle du schéma, des collisions de noms, des identités des fiches et des empreintes des fichiers.
- Transaction unique pour les documents et le reçu de publication. Nettoyage des nouveaux fichiers en cas d'échec. Les hooks qui tentent un commit intermédiaire sont refusés. Les hooks WooCommerce inspectés programment leurs synchronisations après commit.
- Reçu persistant : une réponse perdue peut être reprise sans réappliquer le lot. Tant que le résultat cible est incertain, l'état reste `Publication` et la copie ne peut pas être rouverte ou abandonnée.

Documents transférables : `Item`, `Item Price`, `Pricing Rule`, `Product Bundle`, `UOM`, `Brand`, `Item Group`, `Item Attribute`, `Price List`, `Garantie Produit`, `Dossier Produit` avec ses tables, `Document Produit` et nouvelles pièces jointes `File` de ces dossiers, versions ou articles. Les nouveaux documents sont ordonnés selon leurs dépendances.

Dans une publication ordinaire, les suppressions, fusions, modifications de schéma/Custom Fields et déplacements de pièces jointes existantes sont exclus. Les stocks, factures, règlements et écritures comptables ne sont pas publiés. Les références de fichiers doivent être des URL locales explicites ; les images uniquement enfouies dans du HTML ne sont pas découvertes automatiquement.

La copie contient les données réelles de la source et reste destinée à des utilisateurs internes autorisés. L'isolation porte sur la base et les fichiers du site : ce n'est pas un conteneur dédié ni une frontière de sécurité contre du code serveur malveillant. Les applications et leurs versions doivent être identiques entre source et copies. Pour l'isolation réseau complète, appliquer aussi une politique réseau au déploiement.

## Déploiement et configuration

Le provisionneur et le processus de publication utilisent le Python du bench et des chemins locaux. Le déploiement recommandé place le coordinateur et les copies dans le bench de la source. `source_bench` permet un autre bench accessible par le système de fichiers ; ce paramètre ne lance pas de commande SSH et ne rend pas un serveur distant accessible automatiquement.

Prérequis : worker Frappe `long`, Redis, clients `mariadb` et `mariadb-dump`, droits locaux de création de sites, et compte MariaDB de provisionnement. Ce dernier doit pouvoir créer et supprimer les bases et utilisateurs des copies, importer les données et vérifier l’identité de chaque base. Le dump utilise les identifiants de lecture de la source.

Installer les trois DocTypes sur le coordinateur et la source **avant** d'ouvrir une copie : `Session Articles MCP`, `Publication Articles MCP`, `Renommage Session Articles`. Utiliser le processus habituel de migration du dépôt après revue de ses autres patches. Pour une recette limitée, les trois schémas peuvent être synchronisés via `frappe.reload_doc('customize_erpnext', 'doctype', ...)` avec les noms de dossiers correspondants. Le transfert de fichiers utilise le support `File.flags.copy_from_existing_file` présent dans ce bench ; déployer également cette version de Frappe sur la cible si elle en diffère.

Exemple pour la recette sur le coordinateur DEV local.

```json
{
  "articles_sessions": {
    "enabled": true,
    "source_site": "mysite.localhost",
    "source_label": "DEV Aqua World",
    "db_admin_file": "/chemin/prive/articles-db-admin.json",
    "site_suffix": ".localhost",
    "url_template": "http://{site}:8000",
    "max_sessions_per_user": 1,
    "minimum_free_bytes": 0
  }
}
```

`max_sessions_per_user` est facultatif. Une valeur explicite, par exemple `3`, prime sur le défaut de `1`. Une baisse du plafond laisse les sessions existantes intactes et bloque les nouvelles ouvertures tant que le nombre de sessions actives atteint ou dépasse la limite.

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

### Contenu et mesure de la copie

Le dump MariaDB conserve le schéma de toutes les tables. Les tables métier sont importées dans une seule transaction de lecture, y compris factures, lignes, écritures GL, mouvements de stock et séries. Le provisionneur utilise `mariadb-dump --ignore-table-data` pour les journaux et archives. Les commentaires des types du catalogue et de leurs pièces sont importés dans une deuxième lecture filtrée. Le réglage facultatif `articles_sessions.empty_tables` remplace la liste des journaux vidés. Les noms admissibles sont ceux de `JOURNAUX` dans `copie_allegee.py`. Une liste vide conserve ces journaux. Le filtre des commentaires s’applique toujours.

Le manifeste rassemble les rattachements File et les champs Attach et Attach Image du catalogue, dont les photos d’articles, sources et illustrations de dossiers, PDF privés, marques, en-têtes et designs d’emballage. Une référence locale déjà absente est comptée. Les métadonnées File restent disponibles pour le renommage. La copie désindexe les empreintes des fichiers omis pour qu’un nouvel ajout puisse fournir ses propres octets. La publication exige le contenu de chaque fichier retenu dans la revue.

Pour les designs d’emballage, une copie conserve les plans courants, les images de la galerie et les fichiers cités dans les champs, les textes, le JSON et les tables enfants du catalogue. Le provisionneur écarte les octets d’un ancien PDF quand son nom correspond au plan généré pour ce design, que son en-tête est bien celui d’un PDF et que son URL ne sert plus. Un autre rattachement ou un lien dans un commentaire rédigé conserve le fichier. Frappe crée automatiquement une entrée d’historique à chaque ajout de pièce. Cette entrée seule ne maintient pas une ancienne version. Les fiches File des plans écartés restent dans la base restaurée. La désindexation précède l’écriture de l’instantané de départ, donc la publication et son annulation ne reçoivent aucune opération pour cette omission.

Après l’ouverture, lire `private/articles-session/mesures.json` dans le nouveau site. Additionner `octets_base_estimes`, `octets_fichiers` et `octets_instantane` pour estimer l’occupation et relever `duree_secondes`, `fichiers` et `fichiers_absents`. Les nouvelles copies indiquent aussi le nombre de PDF présents à la source dont la copie a omis les octets (`fichiers_ecartes`) et leur taille cumulée sur disque (`octets_fichiers_ecartes`). Le champ base est l’estimation données + index de MariaDB. Le contrôle initial d’espace tient compte du dump temporaire, de la restauration et d’une marge. `minimum_free_bytes` permet d’imposer un plancher supplémentaire.

### Photos et Documents produit

Le compte MCP Articles utilise le rôle `Assistant Articles`. Sur la source de production, prévoir pour ce compte un rôle dédié avec lecture et écriture sur `Item`, lecture, création et écriture sur `Dossier Produit` et `Document Produit`, et lecture seule sur `Brand`, `Manuel Article` et `Letter Head`. Aucun droit d’administration ou de validation humaine n’est nécessaire. Le studio charge les listes de manuels et d’en-têtes même lorsque le dossier est vide. Filtrer silencieusement les manuels ferait disparaître des sources proposées à la rédaction. Chaque fichier reste soumis au contrôle de lecture du studio.

Une nouvelle copie reprend les droits de la source à sa création et conserve les PDF du champ `Manuel Article.pdf_source`. Les autres pièces du manuel ne sont copiées que si le catalogue les utilise aussi. Les copies déjà ouvertes gardent leurs propres droits et fichiers. En cas de refus, le MCP indique `PERMISSION_DENIED`, le nom de l’outil et le type de document quand Frappe permet de l’identifier sans divulguer de données privées.

Dans une nouvelle copie, `ajouter_images_article` et `definir_image_principale` préparent les photos. Lorsque le circuit direct est désactivé, `preparer_dossier_produit`, `generer_fiches_techniques`, `corriger_document_produit` et `lancer_document_produit` utilisent les droits et les validations du studio. Suivre le dossier avec `suivre_documents_produit`. La revue attend la fin des traitements et donne le nom et la taille des fichiers. Les opérations portent sur les versions, leurs tables et leurs pièces privées. `telecharger_document_produit` renvoie le PDF de la copie pour relecture. Le reçu permet de contrôler ses octets à l’annulation.

Pour une génération IA autorisée en copie (`ia_du_site=1` sur demande expresse uniquement), renseigner dans `articles_sessions` le nom DNS exact du fournisseur dans `document_ai_host` et le chemin absolu d’un fichier privé (0600) contenant uniquement la clé dédiée dans `document_ai_key_file`. Le worker sait appeler un fournisseur compatible OpenAI Chat Completions en HTTPS sur le port 443, au chemin `/v1/chat/completions`. La requête et chaque destination sont contrôlées dans le client du traitement. Seul le chemin de la clé est transmis à la copie. Le suivi de consommation natif s’effectue dans sa base. L’aperçu, la correction d’une version et la composition locale de son PDF fonctionnent sans fournisseur. La publication transfère les octets déjà relus et n’engage aucun nouvel appel IA.

### Rétention

Le réglage `articles_sessions.retention_days` indique le nombre entier de jours de conservation. En attendant la décision de Wassim sur le défaut proposé de sept jours, l’absence de réglage suspend la purge. Le job quotidien et le bouton **Purger maintenant** appliquent le même filtre strict. Une session publiée se calcule depuis `published_at` (date de modification pour un ancien reçu sans ce champ). Une session abandonnée se calcule depuis sa dernière modification. Le bouton s’affiche pour un System Manager sur une session éligible. La base et le répertoire de la copie sont supprimés après contrôle d’identité. Le registre de sessions et les reçus restent consultables, y compris pour préparer une annulation.

Sur `/sessions-articles`, un System Manager peut déplier **Copies sans session connue** pour lire leur nom, la date de modification du répertoire en UTC et le volume de ses fichiers. L’estimation de la base s’ajoute si le serveur du provisionneur peut la fournir. Cet inventaire est en lecture seule. La tâche de purge part exclusivement des sessions terminales enregistrées.

Après une coupure de worker en état `Publication`, relancer le même outil avec la même empreinte, ou utiliser la fonction administrative `customization_app.sessions_articles.worker.recuperer_publications`. Le reçu source résout une publication déjà commise. En cas de conflit explicite avec la production, repartir d'une copie fraîche pour reprendre les changements concernés ; cette version ne propose pas de rebase automatique.

Les synchronisations externes après commit ont leur propre suivi. En cas de publication incertaine, garder le mode sessions activé et contrôler le reçu ERPNext avant de vérifier WooCommerce. Hors sessions et hors combiné DEV, le connecteur Articles annonce la version historique 1.0.0 et reconnaît les 23 outils de `17c9c96`, avec leurs schémas historiques. Les outils étendus hors sessions exigent les deux réglages du combiné DEV. Avec les sessions actives, le processus source contrôle chaque lecture avec son propre catalogue et refuse tout outil d’écriture sur cette voie. Les deux outils de définition de Custom Fields indiquent qu’une migration de schéma distincte est requise.

## Recette sur DEV

Depuis `frappe-bench/sites`, lancer `../env/bin/python -B ../apps/customization_app/customization_app/tests/check_validateur_sessions_dev.py`. Le script utilise le provisionneur local configuré dans le DEV et une copie neuve désinfectée. Le coordinateur et la cible sont dans cette copie. La file, la réponse de la seconde copie et le gel sont simulés. Le test vérifie les refus, le plafond, le tri, la publication du lot (article, prix, changement de photo, version avec PDF privé et unité), les traces puis l’annulation. Il affiche les types pour lesquels les droits propres du compte de recette ne suffisent pas. La transaction est annulée et le site jetable est supprimé après contrôle de propriété.

Pour les médias sur `mysite.localhost`, un responsable peut rétablir les droits du rôle `Medias Documents MCP DEV` après restauration avec la commande suivante, depuis `frappe-bench`. Elle exige le mode développeur et le catalogue MCP DEV actif.

```sh
bench --site mysite.localhost execute customization_app.configurer_medias_documents_dev.retablir_apres_restauration
```

Depuis `frappe-bench/sites`, avec `ARTICLES_TEST_DB_ADMIN_FILE` défini, lancer `../env/bin/python ../apps/customization_app/customization_app/tests/check_fiche_technique_mcp_dev.py`. Cette recette utilise le compte MCP DEV sur AP-P ou son parent et une copie neuve. Deux rédactions passent par un fournisseur factice intercepté avant le réseau. Les tâches sont exécutées sur la connexion de la copie. Le test vérifie les PDF, le refus d’approbation du compte technique, l’approbation simulée avec un compte distinct, la publication locale et le téléchargement à l’identique. Les fichiers publiés vont dans un répertoire temporaire. La recette annule les transactions puis supprime sa propre copie.

Depuis `frappe-bench/sites`, lancer `../env/bin/python ../apps/customization_app/customization_app/tests/check_lectures_directes_dev.py`. Le script simule une session en revue pour vérifier le refus et la reprise, puis effectue neuf lectures réelles de `mysite.localhost` et vérifie le refus d’écriture par le serveur et par le processus source. Il fonctionne en lecture seule, sans provisionnement et sans consulter les sessions réelles.

Les tests n'utilisent pas la production. Le contrôle complet `tests/check_sessions_articles_dev.py` crée une vraie copie MariaDB + fichiers de `mysite.localhost`, vérifie l'édition et le renommage isolés, le gel, le refus d'approbation technique, la validation humaine, le conflit sans écriture partielle, la conservation d'un champ indépendant et la reprise via reçu.

`tests/check_publication_articles_dev.py` injecte une panne au milieu d'un lot puis vérifie sa reprise : nouvel article, prix, pièce jointe, annulation des fichiers en cas d'échec et absence de double publication. Les fixtures source sont nettoyées.

`tests/test_sessions_articles.py` couvre aussi les tables enfants concurrentes, collisions, schémas incompatibles, identité d'une fiche recréée, chaînes de renommage, absence de repli direct et état incertain après une réponse perdue.

`tests/check_sessions_articles_ui_dev.py` vérifie le portail réel et les échanges de la carte avec un hôte MCP Apps local dans Chromium. Une vérification dans le ChatGPT effectivement connecté reste nécessaire après déploiement et rafraîchissement du connecteur.

## Corriger l’unité de stock avec ses mouvements

Appeler `preparer_changement_unite(session, article, nouvelle_unite, facteur, motif)` dans **la même session** que le renommage, les modifications de fiche, les corrections de prix et les changements des autres articles. Indiquer le code actuel de l’article. Un renommage ultérieur met à jour le code affiché dans la revue. Répéter cet appel pour chaque article existant à convertir. La même copie accepte plusieurs articles, avec **une seule conversion par article**.

Le facteur indique combien d’anciennes unités forment une nouvelle unité. Ne jamais le deviner. En cas de doute, le demander à l’utilisateur.

- **Unité mal saisie** · Avec le facteur 1, seuls les libellés d’unité changent sur la fiche, dans la table des unités, les tarifs et les documents. Le sac de 25 kg vendu à 250 DT reste à 250 DT. Pour `A-C-25kg` renommé `A-C-S25`, choisir `Sac-25 Kg` et le facteur 1.
- **Changement d’échelle** · Pour passer de « 100 Gram » à « Kg », saisir 10. Les quantités en cartons gardent leur unité commerciale. Leur équivalent en stock et leur facteur changent. Un prix saisi avant la conversion est converti lui aussi. Un prix saisi après est déjà dans la nouvelle unité.

En cas de refus, la copie reste à son état de départ. Après une préparation réussie, répéter la même demande retrouve son aperçu. Pour remplacer une conversion dans une session ouverte, lire l’identifiant de la ligne `unite` de cet article avec `voir_changements_session`, la retirer avec `retirer_changement_session`, puis préparer la nouvelle conversion. Les autres conversions, renommages et corrections restent en place. Un tarif converti puis corrigé est ramené exactement à l’unité initiale lors du retrait. Par exemple, 18 DT par kg redevient 1,8 DT pour 100 g. Un arrondi nécessaire bloque le retrait.

Appeler `preparer_revue_articles` et ouvrir le lien de revue. Chaque article a son propre bloc dans **Changements d’unité**. À partir de trois articles, déplier la ligne pour voir le détail. Le bloc présente les unités historiques équivalentes, le motif, le stock et son coût par entrepôt, la valeur conservée, les tarifs, le nombre de lignes par type et les données à vérifier. Il se valide en entier. Les cases **Garder** portent sur les autres changements. L’avant et l’après des corrections de prix s’expriment dans la nouvelle unité. Pour publier sous le code d’origine, retirer le renommage dans la copie avant la revue.

### Ordre de publication et d’annulation

Les nouvelles revues portent une liste `plan.unites`. Les copies, revues et reçus avec un seul `unite` restent lisibles sans modifier leur empreinte enregistrée. Le responsable valide une seule empreinte pour toutes les conversions, les opérations et les fichiers retenus. La source exécute ces étapes dans une seule transaction.

1. Verrouiller chaque article sous son code d’origine, les lignes et les plages de recherche des mouvements. Recalculer et vérifier toutes les conversions avant la première écriture. Les sauvegardes de la fiche dans la copie peuvent renouveler les dates de modification du catalogue. Dans ce cas, l’empreinte compare les identités et les valeurs métier du catalogue et conserve les horodatages des mouvements et des factures.
2. Appliquer et vérifier ensemble les conversions. Une facture commune conserve un seul total de quantités, ajusté par la somme des écarts de chaque article. Le retrait d’une conversion enlève uniquement sa contribution. Deux conversions qui changeraient la même ligne hors total sont refusées dès la préparation. Comparer les corrections retenues au catalogue converti, renommer les articles puis appliquer les créations et les modifications par les méthodes natives ERPNext.
3. Enregistrer ensemble les commentaires et le reçu, avec le catalogue intermédiaire, les changements d’unité et l’empreinte finale. Un échec annule le lot. La reprise retrouve le reçu sans appliquer la conversion deux fois.

Pour annuler, choisir **Préparer l’annulation**. La source contrôle le reçu, les documents et les mouvements avant de proposer le lot inverse et les revérifie avant d’écrire. Tout conflit bloque l’ensemble. Après validation, rétablir d’abord les anciens codes et les champs du catalogue, puis inverser les conversions à partir des valeurs de chaque ligne du reçu. Cette opération rétablit aussi les lignes déjà dans la nouvelle unité et retire une unité ajoutée à la fiche. Les numéros des pièces, les montants des lignes, les totaux monétaires et les écritures GL sont conservés.

Les articles suivis par lot ou numéro de série, les modèles, les variantes et les conversions qui exigeraient un arrondi sont refusés. Une règle de prix dont le seuil est partagé avec d’autres articles exige une décision sur ce seuil. Les nomenclatures et ordres où l’article est lui-même le produit fabriqué demandent une vérification des quantités de fabrication. Les lignes de composants ayant `item_code` et `stock_uom` font partie de la conversion.

L’aperçu inclut les quantités de pilotage du stock, de stock cible, des modèles de transformation et les unités explicites des modèles de BL virtuels. Il signale les quantités dont le sens dépend d’une autre application, notamment les comptages par zone, cartons d’import, échanges Aramex, quantités de sourcing, liens du catalogue et fiches tarifaires de ristourne. Pour un article synchronisé avec WooCommerce, l’alerte sur le changement d’échelle du prix et du stock apparaît uniquement si le facteur diffère de 1.

### Recette DEV du lot mixte

Depuis `frappe-bench/sites`, avec `ARTICLES_TEST_DB_ADMIN_FILE` défini, lancer `../env/bin/python ../apps/customization_app/customization_app/tests/check_unite_meme_session_dev.py`. Le script utilise uniquement `mysite.localhost` en mode développeur. Il exige l’article de départ en Kg, le nouveau code libre et l’unité cible active. Il prépare une copie neuve, publie le lot puis son inverse sur la connexion DEV de la recette, vérifie les valeurs, annule la transaction du coordinateur et supprime sa propre copie avec les contrôles d’identité de la purge.

### Recette DEV de deux conversions

Depuis `frappe-bench/sites`, avec `ARTICLES_TEST_DB_ADMIN_FILE` défini, lancer `../env/bin/python ../apps/customization_app/customization_app/tests/check_plusieurs_unites_dev.py`. La recette chronomètre la préparation, la revue, la publication et l’annulation dans une copie neuve. Elle vérifie les valeurs métier après annulation, puis les empreintes des deux articles après rollback et nettoie sa propre copie.

Le sel `S-S25` passe de Pièce à Sac-25 Kg au facteur 1, y compris les lignes historiques en Unité. Si `A-C` est en 100 Gram, il passe en Kg au facteur 10. Si la fiche a déjà été publiée sous le code `A-C-1KG`, la recette effectue le trajet de Kg vers 100 Gram au facteur 0,1. L’annulation ramène alors le stock en Kg au facteur 10. Aucune session existante n’est reprise.

Pour tester l’écran sans site depuis le dépôt, lancer `node customization_app/tests/check_sessions_articles_refresh.js`. Avec Chromium et Playwright installés, lancer aussi `../../env/bin/python customization_app/tests/check_sessions_articles_refresh.py`.
