# MCP catalogue étendu sur DEV

Au 14 décembre 2026, le catalogue combiné DEV annonce la version 1.0.0, avec 81 outils dans le mode historique
et 77 avec les sessions Articles. Les versions et décomptes de novembre ci-dessous datent les recettes précédentes.

Évolution du 17 novembre 2026 : catalogue **0.8.1 / 80 outils**, photos multiples,
pilotage de Documents produit IA et téléchargement des PDF. Voir [médias et documents DEV](mcp_medias_documents_dev.md)
pour les outils, le comptage, les droits activés et la recette. Les sections
ci-dessous conservent l'historique des versions précédentes.

Le serveur général peut exposer les outils Articles et Catalogue avec le compte
assistant existant. L'activation exige **developer_mode=1** et
**assistant_catalogue_dev=1** dans la configuration du site. Le compte technique
doit porter les rôles Assistant ChatGPT et Assistant Articles. Aucun droit
général sur les documents ERPNext n'est ajouté à ces rôles.

Le catalogue combiné `mcp_dev` version 0.6.0 expose 60 outils à travers
`customization_app.mcp_chatgpt.serveur`. Le transport et le tunnel existants
restent utilisables. Sans les deux indicateurs, ce point d'entrée garde le
catalogue général ; le serveur Articles séparé conserve son fonctionnement.

## Recherche et ensembles

- `rechercher_articles` : pagination avec total, choix des colonnes, filtres
  validés, inclusion/exclusion de groupes avec leurs descendants, images,
  modèles, variantes, stock et ensembles. Les valeurs SQL sont paramétrées.
  Sans filtre, tout le catalogue actif est parcouru ; `inclure_desactives=1`
  inclut aussi les articles désactivés. Recherche par code-barres exact disponible.
- Exemple sans photo hors services : `sans_image=1`,
  `exclure_groupes=["Services & Interventions"]`. Ne pas filtrer simplement
  sur les articles stockés : les ensembles sont souvent non stockés.
- `rechercher_ensembles` : composition et recherche inverse par composant.
- `modifier_catalogue_lot` : liste explicite de 100 opérations maximum parmi
  modifier_article, modifier_champs, definir_prix, modifier_ensemble.
- `remplacer_composant` : remplacement dans une sélection explicite d'ensembles,
  avec facteur de quantité. Un composant déjà présent reçoit la somme.

Les deux outils de lot font un aperçu par défaut. `appliquer=1` exécute les
validations natives et sauvegardes dans une transaction annulée à la première
erreur. L'aperçu du lot vérifie les cibles et arguments ; les validations métier
complètes s'effectuent lors de l'application. Les outils Articles existants
restent disponibles pour créer/modifier fiches, prix, photos, groupes, variantes
et ensembles. Les écritures gardent les commentaires d'audit de l'assistant.

## Promotions ERPNext

`listes_prix` expose les noms exacts, types vente/achat, devises et états.
`rechercher_tarifs` parcourt les tarifs d'un article dans toutes les listes ou
filtre par liste, date, montant, client/fournisseur. Il donne les identifiants,
unités, conditionnements et périodes de chaque ligne Item Price.
`enregistrer_tarif` crée ou modifie une ligne précise, avec aperçu et contrôle
facultatif de modification concurrente. Il conserve l'article et la liste lors
d'une modification ; les dates, montant et conditions restent modifiables.

`creer_article` accepte plusieurs prix dès la création. `definir_prix` modifie
uniquement le tarif de base courant, jamais un tarif client, de lot, d'une autre
unité ou à durée limitée. Une ambiguïté est refusée ; utiliser alors l'identifiant
exact avec `enregistrer_tarif`. Les prix affichés sur les fiches sont les tarifs
génériques valides aujourd'hui, sans confondre un ancien tarif modifié récemment.

`schema_promotions` décrit les champs natifs autorisés de Pricing Rule.
`rechercher_promotions` et `fiche_promotion` incluent les règles générées par un
Promotional Scheme. `enregistrer_promotion` crée/modifie/active/désactive une
règle autonome, avec aperçu validé par défaut et contrôle facultatif de la date
de dernière modification. Les nouvelles règles sont désactivées par défaut.

Pour une promotion propre à une liste, définir `valeurs.for_price_list`.
`rechercher_promotions(liste_prix=..., inclure_generales=0)` retrouve les règles
propres à cette liste ; la valeur 1 inclut aussi les règles générales candidates
compatibles avec le type vente/achat et la devise de la liste. La simulation avec
`liste_prix` vérifie l'application réelle. Une promotion sur plusieurs listes
distinctes se représente par une règle par liste, chacune dans sa devise.

Fonctions : remises en pourcentage ou montant, prix imposés, articles offerts,
quantités et montants minimum/maximum, périodes, clients/groupes, listes de prix,
marques, familles, priorités et récursion natives ERPNext. Aucun champ Python,
doctype arbitraire, SQL ou suppression n'est exposé. Les règles générées restent
à modifier dans leur programme source ERPNext pour préserver leur synchronisation.

`simuler_promotions` calcule les règles applicables aux lignes d'un panier via
le moteur ERPNext et un document de vente temporaire en mémoire. Il accepte le
client, la date, l'entrepôt et une liste de vente dans la devise de la société.
Il ne sauvegarde pas de commande et ne calcule pas la TVA. Le résultat exclut les remises
globales de type Transaction ; les conditions dépendant de champs du devis
complet nécessitent une vérification sur un devis ERPNext.

## Valorisation et compréhension des coûts

Trois outils en lecture seule complètent les fiches et les prix :

- `valorisation_article` : méthode native (Moving Average / FIFO…), quantité et
  valeur du stock par entrepôt, coût unitaire, dernier achat et provenance exacte
  du coût de référence. Les marges convertissent le tarif de vente TTC en HT et
  le coût dans l'unité de vente ; une donnée manquante empêche le calcul.
- `historique_valorisation` : écritures de stock non annulées, filtrables par
  période et entrepôt, avec quantités, taux d'entrée, taux après mouvement,
  valeur après mouvement, variation de valeur et pièce d'origine.
- `valorisation_stock` : total courant de la société, éventuellement filtré
  par entrepôt, famille/sous-familles ou texte. Le total couvre toutes les lignes
  filtrées, même si le détail est paginé. Les articles désactivés et positions
  négatives restent inclus. Les quantités d'articles différents ne sont pas
  additionnées en un faux total d'unités.

La valeur de stock provient de `Bin.stock_value`, dans la devise de la société
du MCP. Le coût de référence reprend l'ordre de repli de la fiche article :
pondération des taux des stocks positifs, dernier mouvement non annulé quand il
n'y a plus de stock positif, valeur de la fiche, puis dernier achat si le coût
obtenu n'est pas positif. Les replis sont nommés et ne sont jamais ajoutés à la
valeur de stock. Les écarts quantité × taux / valeur enregistrée sont signalés.

Un bundle non stocké est estimé par la somme des coûts des composants, en tenant
compte des quantités et conversions d'unité. Un composant sans coût ou conversion
rend le total incomplet : le sous-total connu reste affiché séparément, sans
marge inventée. Les bundles ne sont pas ajoutés une seconde fois à la valeur
globale du stock. Le pourcentage de marge fourni est rapporté au prix de vente
HT (taux de marque), pas au coût d'achat.

Ces lectures ne modifient ni stock, ni taux, ni méthode de valorisation et ne
constituent pas un rapprochement avec la comptabilité. L'historique correspond
au grand livre dans son état actuel après d'éventuels recalculs ERPNext.

## Vérification et exploitation

Depuis frappe-bench :

```sh
env/bin/python -m unittest customization_app.tests.test_assistant_articles customization_app.tests.test_mcp_chatgpt customization_app.tests.test_assistant_catalogue customization_app.tests.test_assistant_valorisation
env/bin/python apps/customization_app/customization_app/tests/check_catalogue_dev.py
/workspace/development/mcp-dev-tunnel/dev-tunnel check
/workspace/development/mcp-dev-tunnel/dev-tunnel status
```

Le test d'intégration utilise uniquement le site DEV et annule sa transaction :
recherche/pagination, exclusions, lots atomiques, refus d'accès, aperçu de
promotion, remise, prix fixe, article offert, désactivation et composants.
Les tests HTTP doivent vérifier également les dates et tables enfants dans
structuredContent. Les erreurs métier MCP annulent explicitement les écritures
car Frappe commit sinon un POST HTTP 200 même lorsque `isError=true`.

Dans ChatGPT, sélectionner le plugin privé **Aqua World ERP — DEV**, version
0.4.0, puis vérifier avec `moi` que `environnement=DEV` et que les nouveaux outils
sont présents. Le tunnel et le serveur local doivent rester actifs.

Pour désactiver le catalogue combiné, remettre `assistant_catalogue_dev=0`.
Les données métier ne sont pas modifiées par ce réglage. Les secrets du tunnel
et du compte ERP ne doivent jamais être placés dans le paquet du plugin.

## Diagnostic du 10 novembre 2026 et création depuis ChatGPT

Les trois appels `moi({})`, `attributs_articles({})` et
`chercher_article({"texte":"armoire","limite":30})` échouaient aussi en HTTP
direct sur DEV : HTTP 200, `isError=true`, texte vide. L'exception réelle était
`frappe.PermissionError`, levée par `frappe.only_for` car le compte technique
avait **Assistant ChatGPT**, mais pas **Assistant Articles**. Le tunnel était
connecté, les arguments arrivaient correctement et les deux indicateurs DEV
étaient actifs. Le rôle applicatif manquant a été réaffecté uniquement dans
`mysite.localhost`, sans permission générale sur les DocTypes.

Le transport renvoie désormais un message et un `structuredContent` exploitables :
`PERMISSION_DENIED` pour les droits, `INVALID_ARGUMENT` pour le format/la signature,
`VALIDATION_ERROR` pour les refus métier, `INTERNAL_ERROR` avec référence pour une
panne inattendue. Les erreurs internes et leurs journaux n'incluent ni message
brut d'exception ni valeurs locales/en-têtes. Un échec HTTP annule la transaction.
Après une restauration de base DEV, vérifier à nouveau les deux rôles du compte ;
les tests ne les ajoutent plus silencieusement.

Le nouvel outil `enregistrer_attribut` permet à ChatGPT de créer/réutiliser un
attribut à choix ou d'ajouter des valeurs. Exemple d'**aperçu sans écriture** :

```json
{
  "nom": "Configuration électrique",
  "valeurs": [
    {"valeur": "Monophasé 230 V", "abrege": "MONO230"},
    {"valeur": "Triphasé 400 V", "abrege": "TRI400"}
  ]
}
```

`appliquer=1` enregistre lorsque la création est demandée. Même nom, valeurs et
abréviations : réutilisation sans doublon. Le renommage, la suppression des
valeurs et les changements d'abréviations existantes sont refusés ; ils pourraient
modifier les codes d'anciennes variantes. Les attributs numériques et désactivés
ne sont pas modifiés par cet outil.

Pour des variantes stockées avec parent de regroupement :

1. `moi` doit confirmer `environnement=DEV` et `site=mysite.localhost`.
2. Rechercher les articles, composants, groupes et attributs existants.
3. Réutiliser/créer l'attribut avec `enregistrer_attribut`.
4. `creer_modele` avec `attributs=["Configuration électrique"]`, `stock_suivi=0`.
5. `creer_variante` avec une valeur de cet attribut et `stock_suivi=1`, sans
   `composants` et sans `prix` : aucun Product Bundle ni tarif créé.
6. Les spécifications communes se renseignent dans la description du modèle ;
   les descriptions propres aux variantes avec `modifier_article` après création.
7. Relire `fiche_article` : `attributs_modele`, `variantes`, `variante_de`,
   `attributs`, `stock_suivi`, `sync_site_web` et `url`. Rechercher les codes et
   combinaisons avant une reprise ; les créations refusent les doublons.

Vérification supplémentaire, sous le vrai compte MCP et sans court-circuiter les
permissions :

```sh
env/bin/python apps/customization_app/customization_app/tests/check_mcp_variants_dev.py
```

Ce test crée uniquement des fixtures `MCP-TEST-*` dans une transaction annulée,
vérifie les aperçus, la réutilisation de l'attribut, ses ajouts sans renommage,
un parent non stocké et deux variantes stockées, les descriptions, l'absence de
prix/bundle/mouvement de stock et les refus pour Guest. Aucune gamme d'armoires
n'est créée par cette correction ; sa création reste à déclencher depuis ChatGPT.

## Éditeur natif de fiches Article — DEV 0.6.0

L'éditeur `assistant_editeur_articles` concerne tous les articles. Ses trois outils
`schema_article`, `lire_fiche_article` et `editer_article` utilisent les métadonnées
actuelles de `Item` et de chaque table enfant ; les champs personnalisés et tables
ajoutés par ERPNext apparaissent sans modification du connecteur. Les champs
cachés dans l'interface restent accessibles lorsque leurs permissions l'autorisent.

- `schema_article(code?, table?, ligne?)` décrit types, options, liens, caractère
  obligatoire, conditions, niveaux de permissions, caractère modifiable et motif
  précis des restrictions. `ligne` évalue les conditions pour un identifiant de
  ligne enfant existante. Sans article/ligne, les conditions utilisent un document
  vierge ; les contrôleurs restent l'autorité lors de la sauvegarde.
- `lire_fiche_article(code, champs?, tables?)` lit les valeurs et les tables avec
  leurs identifiants `name`, ainsi que le jeton de version `modifie_le`. Les champs
  sans permission de lecture sont exclus ; les Password restent masqués.
- `editer_article(code, valeurs?, tables?, appliquer=0, modifie_le?, motif?)`
  présente l'avant/après sans sauvegarde. `appliquer=1` exige la version exacte
  lue dans la fiche ou l'aperçu. Un conflit oblige à relire et refaire l'aperçu.

Les noms/types viennent des métadonnées, sans liste blanche de champs métier.
Un champ absent reste inchangé ; `null` ou `""` demandent son effacement. ERPNext
peut refuser l'effacement (champ obligatoire), le normaliser (nombre vide → 0)
ou rétablir une valeur calculée. Les valeurs réellement sauvegardées et les
normalisations sont renvoyées après `doc.reload()`.

Exemple d'aperçu, à adapter à un code et des identifiants réels :

```json
{
  "code": "CODE-EXISTANT",
  "valeurs": {
    "description": "<p>Description demandée</p>",
    "custom_web_short_description": null
  },
  "tables": [
    {"table": "barcodes", "operation": "ajouter", "valeurs": {"barcode": "CODE-BARRES"}},
    {"table": "uoms", "operation": "modifier", "name": "ID-LIGNE-LU", "valeurs": {"conversion_factor": 2}}
  ],
  "appliquer": 0
}
```

Les lignes existantes utilisent leur `name` ; l'indice `idx` n'est pas leur
identifiant. Le retrait est exclusivement explicite :
`{"table":"barcodes","operation":"retirer","name":"ID-LIGNE-LU"}`.
Une ligne appartenant à une autre table/article est refusée. Les listes de tables
passées dans `valeurs` sont refusées : aucun remplacement complet implicite.

### Permissions, validations et atomicité

Contrairement aux anciens outils privilégiés, cet éditeur ne pose aucun
`ignore_permissions`, `ignore_validate`, `ignore_mandatory`, ni écriture directe
dans les tables. Il vérifie la lecture/écriture du document, les User Permissions,
les niveaux de champs du parent et des enfants, puis sauvegarde avec `doc.save()`.
Un changement d'`is_stock_item` est accepté si les contrôles ERPNext le permettent ;
le contrôleur refuse notamment les changements incompatibles avec des transactions
validées. Les identifiants, champs calculés et quantités comptables ne sont pas
édités directement. Le schéma indique les opérations dédiées (renommage natif,
Stock Reconciliation/Stock Entry, BOM par défaut, Item Manufacturer).

L'aperçu vérifie les types, références, permissions et conditions de métadonnées.
**Il ne lance pas les hooks/validations complètes**, certains écrivant ailleurs
(BOM, variantes, descriptions de tarifs). La réponse annonce
`validation_complete=false`. L'application lance tous les contrôles natifs ; un
échec, y compris après l'écriture dans un hook, annule toute la transaction et
les callbacks après commit. Les journaux de stock ne sont jamais corrigés par
affectation directe d'un champ.

Les conditions simples `eval:` (références doc/parent, comparaisons, booléens,
listes, `in_list`) sont interprétées sans exécution de code. Une expression JS
personnalisée non prise en charge ou un `fn:` est signalé comme restriction du
connecteur ; elle n'est jamais ignorée pour autoriser une écriture. Les validations
des contrôleurs et scripts serveur s'exécutent normalement lors de l'application.

Les erreurs distinguent `origine=connecteur`, `permission`, `erpnext` ou
`concurrence`, avec un message et, quand connu, le champ/table/opération concernés.
Les erreurs internes restent anonymisées avec référence de diagnostic.

### Variantes et effets natifs

Le résultat annonce les variantes susceptibles d'être mises à jour selon
`Item Variant Settings`, vérifie leurs droits et compare leurs valeurs avant/après
pour la propagation synchrone. Au-delà de 30 variantes, ERPNext programme
nativement une tâche après commit : la réponse l'indique comme différée, sans
prétendre que ces variantes sont déjà mises à jour. Les permissions du compte
et les réglages ERPNext s'appliquent aussi à cette propagation.

Les hooks natifs peuvent recopier nom, description et marque dans les tarifs
existants. Une fiche configurée pour WooCommerce garde sa politique de
synchronisation : cet effet est signalé, aucun réglage de publication n'est
activé automatiquement par l'éditeur.

### Compatibilité et activation

Sur le catalogue DEV, `champs_article`, `lire_champs` et `modifier_champs` gardent
leurs noms et paramètres historiques, mais passent par l'éditeur natif.
`modifier_champs` garde son écriture immédiate historique et accepte désormais
aperçu, tables et version explicite. Sans version fournie à cet ancien outil,
le contrôle protège la concurrence pendant l'appel ; utiliser `editer_article`
avec le jeton obligatoire pour protéger la période entre lecture et application.
Les anciens outils dédiés restent présents ; les instructions interdisent de les
utiliser pour contourner un refus de permission du nouvel éditeur.

Sur `mysite.localhost`, le compte `assistant.chatgpt@aquaworld.local` porte le
rôle **Editeur Articles MCP DEV**, attribué avec l'autorisation de l'utilisateur
le 10 novembre 2026. Ce rôle accorde uniquement `read` et `write` sur Item au
niveau 0, sans création, suppression ni droit comptable supplémentaire. Les
13 règles Item préexistantes et tous les autres droits effectifs sont conservés.
Les outils HTTP `schema_article`, `lire_fiche_article` et `editer_article` en
aperçu ont été vérifiés avec ce compte : 140 champs de métadonnées et 10 tables
exposés pour la fiche testée, aucune modification de la fiche (valeurs et date
de modification identiques après le test). Toute évolution des permissions doit
passer par l'administration native ERPNext autorisée, jamais par l'éditeur.

Après actualisation de la connexion ChatGPT, vérifier la présence des trois
nouveaux outils, puis lire `moi`, `schema_article` et `lire_fiche_article` avant
un aperçu. L'annonce HTTP de 60 outils ne suffit pas à certifier que la liste
mise en cache dans une conversation ChatGPT a été actualisée.

Tests depuis frappe-bench :

```sh
env/bin/python -m unittest customization_app.tests.test_assistant_editeur_articles
env/bin/python apps/customization_app/customization_app/tests/check_editeur_articles_dev.py
```

Les tests d'intégration utilisent un utilisateur temporaire Item Manager, sans
`frappe.flags.in_test` (qui court-circuite certains contrôles), et annulent chaque
transaction. Ils couvrent les champs standards/personnalisés, HTML, null/vide,
types invalides, liens, permissions et niveaux, conditions, concurrence, tables
codes-barres/unités/taxes/défauts/attributs, variantes et rollback après écriture.
Aucun article métier ni permission permanente n'est créé par ces tests.
