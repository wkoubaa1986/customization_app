# Assistant Articles — second plugin ChatGPT (MCP), séparé

Plugin ChatGPT dédié à la **base article** : chercher, lire, créer, modifier, tarifer, illustrer, réorganiser les
groupes, gérer les ensembles de produits et les promotions par liste, article ou groupe. Il est **séparé** de l'assistant ChatGPT (dépenses, versements,
rendez-vous — `docs/assistant_chatgpt.md`) : autre URL, autre utilisateur technique, autre clé, autre jeu d'outils.
On branche l'un sans l'autre, on révoque l'un sans toucher l'autre.

| | Assistant ChatGPT | Assistant Articles |
|---|---|---|
| Point d'entrée | `customization_app.mcp_chatgpt.serveur` | `customization_app.mcp_articles.serveur` |
| Outils | `assistant_chatgpt.py` | `assistant_articles.py`, `assistant_editeur_articles.py`, `assistant_structure_articles.py`, sélection tarifs/promotions de `assistant_catalogue.py` |
| Utilisateur technique | `assistant.chatgpt@aquaworld.local` | `articles.chatgpt@aquaworld.local` |
| Rôle (sans permission) | Assistant ChatGPT | Assistant Articles |
| Patch | `ensure_assistant_chatgpt` | `ensure_assistant_articles` |
| Nom du serveur MCP | `aqua-world-erp` | `aqua-world-articles` |

Seule la mécanique du protocole est commune (`mcp_chatgpt.traiter` / `servir`, JSON-RPC 2.0 : `initialize`,
`tools/list`, `tools/call`, `ping`, Streamable HTTP sans flux SSE).

## Branchement du connecteur

Le serveur Articles 2.0.0 annonce 44 outils dans le mode direct historique et 49 lorsque les sessions sont activées.
Sans configuration Articles, le point d’entrée conserve le mode direct. Le parcours retenu pour la production
exige une copie par travail, une revue et la validation humaine du lot avant publication. La recette DEV précède
l’activation en production. Voir [Sessions Articles](sessions_articles.md).

1. `bench --site <site> migrate` (le patch crée le rôle et l'utilisateur), ou
   `bench --site <site> execute customization_app.patches.ensure_assistant_articles.execute`.
2. Ouvrir l'utilisateur **articles.chatgpt@aquaworld.local** → « API Access » → **Générer les clés**. Le secret
   ne s'affiche qu'une fois : le copier.
3. Dans ChatGPT : **Paramètres → Sécurité et connexion → Mode développeur**, puis **« + » → Créer** une application
   MCP distante :
   - URL : `https://aquaworldservicing.opssync.pro/api/method/customization_app.mcp_articles.serveur?cle=<clé>:<secret>`
   - Authentification : **aucune** (le secret est dans l'URL) ; cocher « Je fais confiance à cette application ».
4. Dans une conversation, activer le plugin « aqua-world-articles ». Les consignes sont intégrées au serveur
   (`INSTRUCTIONS` du module).

Pour révoquer : régénérer ou effacer les clés de l'utilisateur (l'autre plugin n'est pas touché).

## Ce que le plugin sait faire

| Outil | Rôle |
|---|---|
| `moi`, `references` | repères (listes de prix, taux de TVA 7 / 19, unités en usage, marques, entrepôts) |
| `groupes_articles` | les groupes **feuilles** avec leur chemin et leur nombre d'articles |
| `entrepots` | entrepôts actifs, nombre d'articles et quantité dans chacun |
| `chercher_article` | mots (code, nom, description, marque, ordre libre) ou code-barres, **et/ou** filtres : groupe, entrepôt (avec la quantité qui s'y trouve), en rupture, sans image, désactivés compris |
| `fiche_article` | fiche complète : TVA, prix et **marge** par liste, stock par entrepôt, image, codes-barres, zones magasin, descriptions web, variantes ; pour un ensemble : composants, stock au magasin, coût des composants, exemplaires assemblables |
| `articles_a_completer` | ménage : `sans_image`, `sans_prix`, `sans_prix_achat`, `sans_description`, `sans_tva`, `sans_marque`, `en_rupture`, `en_rupture_sans_image` (avec le total) |
| `mes_modifications` | les derniers articles créés ou modifiés par l'assistant |
| `creer_article` | article **simple** : code unique, nom, groupe feuille, unité, TVA, prix par liste, code-barres, volume ; sortie principale au magasin ; pas de synchro site web |
| `modifier_article` | seulement les champs fournis : nom, description, groupe, marque, TVA, code-barres, volume, descriptions web, désactiver (**motif obligatoire**) / réactiver, rupture site web, synchro site web (**image obligatoire**) |
| `renommer_article` | renommer le code via ERPNext, avec mise à jour des liens ; aperçu par défaut, version `modifie_le` obligatoire à l'application, sans fusion |
| `definir_prix` | `{"Vente standard": 750, "Compte Pro": 600, "Achat standard": 126.5}` — vente TTC, achat HT, marges renvoyées |
| `listes_prix`, `rechercher_tarifs`, `enregistrer_tarif` | listes de vente/achat et tarifs précis par article, liste, dates et conditions |
| `groupes_promotions`, `rechercher_articles` | groupes parents/feuilles et articles de leur périmètre, descendants inclus, avec pagination |
| `schema_promotions`, `rechercher_promotions`, `fiche_promotion` | champs disponibles, règles existantes, recherche par liste, article ou groupe exact ciblé |
| `enregistrer_promotion` | créer/modifier/activer/désactiver une règle autonome sur articles ou groupes, par liste ou générale ; aperçu validé par défaut |
| `simuler_promotions` | vérifier les remises et articles offerts d'un panier avec le moteur ERPNext, sur une liste de vente en devise société |
| `image_article` | image principale depuis une URL **publique** (jpg, png, webp, 8 Mo au plus ; adresses locales refusées) |
| `creer_groupe` | groupe feuille sous un groupe parent (jamais sous un groupe qui porte des articles) |
| `deplacer_articles` | range 1 à 100 codes dans un groupe feuille, fiche par fiche : la réponse dit lesquels ont bougé ou été refusés |
| `creer_ensemble`, `modifier_ensemble` | Product Bundle sur un parent existant non stocké ou créé ici ; composants `{"CODE": qté}` ; ajouter / retirer / remplacer, activer / désactiver |
| `attributs_articles` | attributs de variantes et leurs valeurs (avec l'abrégé qui compose le code) |
| `creer_modele` | article modèle (parent de variantes) avec ses attributs |
| `rendre_modele` | un article normal devient modèle, **seulement s'il n'a jamais eu de mouvement de stock** (règle ERPNext) ; sinon la réponse explique quoi faire |
| `creer_variante` | variante d'un modèle : `{"Couleur": "Noir", "Taille": "Grand"}`, code composé par ERPNext (modèle + abrégés) ou imposé, **nom et description composés par le Server Script du site** (« nom du modèle, valeur 1, valeur 2 »), prix propres ; `stock_suivi` force la nature ; `composants` `{"AP-C": 1, "M-75-DF": 1, …}` fait de la variante un article **non stocké** qui est un **ensemble** (modèle lui-même compris) |
| `schema_article`, `champs_article` | métadonnées dynamiques des champs standards/personnalisés et tables enfants ; types, permissions, conditions, restrictions natives |
| `lire_fiche_article`, `lire_champs` | valeurs et tables avec identifiants de lignes `name` et version `modifie_le` ; secrets masqués |
| `editer_article`, `modifier_champs` | édition des champs et opérations explicites ajouter/modifier/retirer dans les tables ; `editer_article` propose un aperçu et exige la version à l'application |
| `creer_fiche_article` | création complète par noms techniques, champs standards/personnalisés et tables, sous les droits natifs ; aperçu par défaut |
| `creer_champ_article`, `lire_champ_article`, `modifier_champ_article` | définition d'un champ personnalisé Item : type, libellé, options, défaut, caractère obligatoire, etc. ; portée : tous les articles |
| `creer_attribut`, `lire_attribut`, `modifier_attribut` | attribut partagé, valeurs et abrégés avec identifiants stables, plage numérique, activation ; articles concernés avant/après |

**Montage « osmoseurs domestiques »** (AP-C, AP-M, SP-P…) : le modèle est suivi en stock (c'est lui qui est acheté
et compté, 50 AP-C en stock), chaque variante est un article non stocké qui est un ensemble : le modèle ×1 + la
membrane + les accessoires de la configuration. Reproduire : `creer_modele` (`stock_suivi=1`), puis `creer_variante`
avec `composants` pour chaque combinaison ; sur un modèle existant, `creer_variante` avec `composants` suffit.
Recette dev du 05/11/2026 : variante AP-C-F-6-U-AM créée en une fois avec ses 6 composants, coût 186,555 et marge
rapportés, puis annulée.

L'éditeur générique du MCP n'utilise plus la liste figée des champs autorisés de l'ancien accès REST.
Champs cachés, nouveaux champs personnalisés et tables sont découverts dans les métadonnées Frappe.
Les droits de document et niveaux de champs, lectures seules, conditions, champs obligatoires et validations
du contrôleur restent applicables. La nature de stock et les attributs des variantes sont modifiables lorsque
ERPNext l'autorise. Les champs système/calculés restent protégés ; un code existant se renomme via l'opération
native ERPNext avec `renommer_article`, pas par affectation directe de `item_code`.

Les tables sont modifiées par opérations explicites, jamais remplacées implicitement. Modifier un abrégé
d'attribut partagé peut renommer les codes des variantes via les hooks du site ; la réponse relit les liens.
Pas de suppression d'article/groupe ni d'écriture arbitraire de stock.

## Renommer un code — version MCP 1.3.0 (23/11/2026)

Le MCP Articles et le catalogue DEV combiné exposent `renommer_article`. Les permissions natives de lecture
et d'écriture sur Item sont requises ; les rôles et droits existants ne sont pas modifiés.

1. Prévisualiser : `renommer_article(code="ANCIEN", nouveau_code="NOUVEAU")`.
2. Appliquer le renommage demandé avec les mêmes codes, `appliquer=1` et la valeur `modifie_le` retournée
   par l'aperçu. Un `motif` facultatif ajoute un commentaire d'audit.
3. Utiliser le `code` retourné pour les appels suivants.

Le nouveau code doit être unique, de 1 à 140 caractères, sans espaces aux extrémités ni caractères de contrôle.
Les validations natives de nom restent applicables. Un code déjà utilisé par un autre article est refusé ;
aucune fusion n'est possible. Un code identique ne déclenche aucune écriture.
La version est contrôlée sous verrou à l'application pour refuser une fiche modifiée depuis l'aperçu.

Le renommage natif met à jour les liens ERPNext : lignes de documents, prix, stock, ensembles, liens des variantes,
tables enfants et pièces jointes. Le nom commercial reste inchangé, sauf s'il était identique à l'ancien code :
ERPNext lui donne alors le nouveau code. Renommer un modèle met à jour le lien `variant_of` de ses variantes ;
cela ne demande pas de renommer leurs propres codes. Les hooks natifs s'exécutent uniquement à l'application.
Pour un article parent d'ensemble, ERPNext met à jour `Product Bundle.new_item_code` mais conserve le nom du
document Product Bundle. L'aperçu le signale : les fonctions qui recherchent cet ensemble par son identifiant
plutôt que par `new_item_code` doivent être vérifiées après renommage.
Une erreur annule la transaction et la reconstruction de l'index de recherche attend le commit.
Les références hors ERPNext, notamment WooCommerce, doivent être vérifiées selon la synchronisation configurée.

Recharger le catalogue du client MCP après mise à jour du serveur. Recette DEV avec rollback :
`env/bin/python apps/customization_app/customization_app/tests/check_renommage_article_dev.py`.

## Promotions — version MCP 1.2.0 (11/11/2026)

Inventaire en lecture seule de `mysite.localhost` : six listes actives en TND,
dont cinq listes de vente (**Vente standard, Compte Pro, Pro Grand Rayon, Quincaillerie, Technicien**)
et **Achat standard**. La base contient 33 règles activées : 23 ciblent des articles et 10 des groupes.
Parmi les règles existantes : « remise compteur Sopal » sur les cinq listes de vente et des réductions
par quantité sur les osmoseurs domestiques. Ce sont des exemples lus en base, pas des promotions créées par cette évolution.

Les outils tarifaires et promotionnels existants du catalogue DEV sont maintenant exposés par le serveur
Articles séparé. Ils utilisent le contrôle de rôle Assistant Articles déjà prévu dans `assistant_catalogue`,
sans attribuer de nouveau rôle ni ouvrir des droits REST. L'URL et le compte Articles restent identiques.

Parcours :

1. `listes_prix` pour choisir les listes exactes ; `groupes_promotions` pour les familles et leurs descendants,
   ou `rechercher_articles` pour sélectionner des articles.
2. `schema_promotions` puis `rechercher_promotions` pour vérifier les options et règles existantes.
3. `enregistrer_promotion(valeurs=..., appliquer=0)` pour valider l'aperçu ; `appliquer=1` pour sauvegarder.
4. `fiche_promotion` puis `simuler_promotions` sur chaque liste concernée et une liste hors cible.

Exemple d'aperçu : remise de 10 % sur **Osmoseurs Domestiques** et tous ses sous-groupes, pour **Compte Pro** :

```json
{
  "valeurs": {
    "title": "Remise osmoseurs Compte Pro",
    "apply_on": "Item Group",
    "item_groups": [{"item_group": "Osmoseurs Domestiques"}],
    "for_price_list": "Compte Pro",
    "selling": 1,
    "buying": 0,
    "currency": "TND",
    "price_or_product_discount": "Price",
    "rate_or_discount": "Discount Percentage",
    "discount_percentage": 10,
    "valid_from": "2026-11-11",
    "valid_upto": "2026-11-30",
    "disable": 0
  },
  "appliquer": 0
}
```

Pour des articles précis, remplacer `apply_on` par `Item Code` et `item_groups` par
`items=[{"item_code":"CODE-EXACT"}, ...]`. `groupes_promotions` inclut les groupes parents et la racine,
contrairement à `groupes_articles` qui conserve sa fonction de sélection des groupes feuilles pour créer un article.
La racine permet de viser tout le catalogue. Le nombre `articles_actifs` inclut les descendants ; les conditions
de date, quantité, client, unité, priorité, etc. déterminent ensuite l'application réelle.

- **Une liste** : renseigner `for_price_list`.
- **Plusieurs listes choisies** : une règle par liste, avec remise identique ou différente.
- **Toutes les listes compatibles** : omettre `for_price_list` ou le mettre à `null`, et vérifier vente/achat et devise.
- **Achat** : `buying=1`, `selling=0`, liste d'achat ; la simulation MCP actuelle couvre seulement les ventes.

Remises en pourcentage/montant, prix fixes, articles offerts, dates et seuils de quantité utilisent les validations
ERPNext. Les nouvelles règles sont désactivées par défaut : `disable=0` est nécessaire pour les activer.
Pour modifier, transmettre `nom` et de préférence `modifie_le` relus dans `fiche_promotion`.
Le filtre `rechercher_promotions(groupe=...)` recherche le groupe **exactement inscrit dans la règle** ;
le filtre `article=...` inclut les règles des groupes ancêtres candidates pour cet article.

Les règles générées par un `Promotional Scheme` restent consultables mais se modifient dans leur programme source.
La simulation ne sauvegarde aucune commande, ne calcule pas la TVA ni les remises globales `Transaction`, et utilise
une liste de vente dans la devise de la société. Elle permet de constater les effets des règles concurrentes.

## Éditeur complet — version MCP 1.1.0 (11/11/2026)

L'URL et le compte technique restent identiques. Le catalogue DEV combiné expose également ces outils.
Recharger le catalogue du client MCP après mise à jour du serveur.

Les outils de l'éditeur complet utilisent exclusivement les permissions natives. Le patch historique crée le rôle
Assistant Articles **sans** droits de DocType ; ce compte ne peut donc pas utiliser l'éditeur complet tant que
des droits n'ont pas été attribués explicitement. Aucun rôle ou droit n'est modifié automatiquement par ce code.
Les anciens raccourcis métier conservent leur fonctionnement ; les trois outils génériques MCP
`champs_article`, `lire_champs`, `modifier_champs` sont désormais routés vers l'éditeur natif.

Proposition d'activation à approuver séparément, pour `articles.chatgpt@aquaworld.local` sur DEV :

| DocType | Droits natifs nécessaires |
|---|---|
| Item | lecture, création, écriture au niveau de champ 0 |
| Item Attribute | lecture, création, écriture au niveau 0 |
| Custom Field | lecture, création, écriture ; restriction utilisateur `allow=DocType`, `for_value=Item`, `applicable_for=Custom Field`, `apply_to_all_doctypes=0` |

Utiliser un rôle dédié, sans `System Manager`, suppression, soumission, annulation ou partage.
Ces droits permettraient aussi l'accès REST natif aux documents autorisés. Les champs de niveau supérieur
nécessitent leurs droits spécifiques. Le renommage des variantes par les hooks reste soumis aux permissions
natives. Cette proposition n'a pas été appliquée ; son attribution doit être validée avant activation.

Exemple pour `creer_fiche_article` :

```json
{
  "valeurs": {"item_code": "EXEMPLE-001", "item_name": "Exemple", "item_group": "Coudes", "stock_uom": "Pièce", "custom_volume_m3": 0.025},
  "tables": [{"table": "taxes", "operation": "ajouter", "valeurs": {"item_tax_template": "TVA 19% - A&S"}}],
  "appliquer": 0
}
```

Pour une fiche existante, lire `lire_fiche_article`, puis envoyer à `editer_article` :

```json
{
  "code": "EXEMPLE-001",
  "valeurs": {"weight_per_unit": 1.5, "custom_web_short_description": null},
  "tables": [{"table": "barcodes", "operation": "ajouter", "valeurs": {"barcode": "1234567890123"}}],
  "appliquer": 0
}
```

Pour sauvegarder, reprendre `modifie_le` de la lecture ou de l'aperçu et passer `appliquer=1`.
Un champ absent est conservé ; `null`/chaîne vide demandent l'effacement. Les valeurs sauvegardées et leurs
normalisations sont relues. L'aperçu ne lance aucun hook ; la validation métier complète intervient à la sauvegarde.

Créer un champ puis renseigner sa valeur sont deux opérations. Exemple pour `creer_champ_article` :

```json
{"champ": "custom_matiere", "libelle": "Matière", "type_champ": "Select", "proprietes": {"options": "PVC\nInox", "insert_after": "description"}, "appliquer": 0}
```

Après application, utiliser `editer_article` avec `valeurs={"custom_matiere":"PVC"}`. Pour modifier la définition,
lire `lire_champ_article`, puis envoyer `proprietes={"label":"Matière principale","options":"PVC\nInox\nLaiton"}`
à `modifier_champ_article`. Les définitions standards ne sont pas réécrites ; leurs **valeurs** restent éditables.
La sauvegarde Custom Field déclenche la mise à jour de schéma Frappe : le DDL MariaDB peut commettre implicitement
des changements et ne bénéficie pas du rollback des simples documents. Un échec renvoie `SCHEMA_UPDATE_FAILED`
et demande de relire la définition/le schéma avant de réessayer.

Exemple pour `creer_attribut` :

```json
{"nom": "Couleur exemple", "valeurs": [{"attribute_value": "Bleu", "abbr": "BL"}, {"attribute_value": "Rouge", "abbr": "R"}], "appliquer": 0}
```

Pour un attribut numérique : `proprietes={"numeric_values":1,"from_range":1,"to_range":10,"increment":0.5}`.
Après `lire_attribut`, `modifier_attribut` accepte `proprietes` et `operations` sur la table `item_attribute_values`.
Une modification/retrait cible le `name` renvoyé en lecture. La version est obligatoire à l'application.
Les suppressions de valeurs utilisées et changements de plage sont validés par ERPNext.

## Garde-fous

- Le rôle historique n'a aucune permission de doctype ; ses outils métier sont gardés par `frappe.only_for`.
  L'éditeur complet requiert des permissions natives explicites comme décrit ci-dessus. La clé du plugin
  articles est refusée (401) sur le plugin assistant, et réciproquement.
- Contrôles avant écriture : code valide et libre, groupe feuille, unité et marque connues, TVA 7 ou 19, listes de
  prix connues, prix non négatifs ; un composant d'ensemble n'est jamais lui-même un ensemble ; le parent d'un
  ensemble n'est pas suivi en stock ; une variante a une valeur valide pour chaque attribut du modèle et sa
  combinaison n'existe pas déjà.
- Chaque écriture est faite **sous** l'utilisateur authentifié. Les outils historiques laissent un commentaire
  « … via ChatGPT (articles) » ; l'éditeur conserve le suivi natif et ajoute le `motif` fourni en commentaire.
- Un article synchronisé avec WooCommerce voit nom et descriptions repartir vers le site à la synchro de nuit : la
  réponse de `modifier_article` le signale.

## Tests

Règles pures et dialogue MCP, sans site :

```
cd apps/customization_app && ../../env/bin/python -m unittest customization_app.tests.test_assistant_articles customization_app.tests.test_assistant_editeur_articles customization_app.tests.test_mcp_chatgpt
```

Recette sur le dev faite le 05/11/2026 (lecture, création, modification, prix, image, groupes, lot, ensembles,
modèles et variantes, champs génériques, point d'entrée HTTP), écritures annulées par rollback.

Recettes complémentaires depuis `frappe-bench` :

```sh
env/bin/python apps/customization_app/customization_app/tests/check_editeur_articles_dev.py
env/bin/python apps/customization_app/customization_app/tests/check_structure_articles_dev.py
env/bin/python apps/customization_app/customization_app/tests/check_promotions_articles_dev.py
```

Toutes les fixtures sont annulées. Le test Custom Field exécute les validations et sauvegardes natives,
mais intercepte `db.updatedb` pour ne pas conserver de DDL : la modification physique de colonne n'est pas
vérifiée sur la base partagée. Le test confirme aussi le refus du compte technique sans permissions natives.

La recette promotions utilise le compte Articles réel sans lui ajouter de droits : création et simulation dans
les cinq listes de vente, règle générale, famille avec descendants, exclusions des autres articles/listes, dates,
seuils, activation, conflit de version, achat, refus Guest et protection des programmes existants. Articles, tarifs
et règles temporaires sont annulés par rollback. La clé API du compte Articles étant absente sur DEV lors de
l'inventaire, le parcours est vérifié par le routeur JSON-RPC réel en processus ; la connexion HTTP distante n'est
pas validée par cette recette.

Le 11/11/2026, 31 tests unitaires MCP/catalogue et 8 tests d’intégration promotions ont réussi.
Le 14/12/2026, le compte du connecteur général disposait du rôle Assistant Articles sur le DEV.
`check_catalogue_dev.py` a réussi avec ce compte. Les huit contrôles de promotions ont également réussi.
La comparaison du catalogue avant et après ces recettes a confirmé l’annulation des écritures de test.
