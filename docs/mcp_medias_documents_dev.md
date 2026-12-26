# MCP DEV : photos multiples et Documents produit IA

Version du catalogue combiné lors de la recette de novembre : **0.8.1, 80 outils**, dont 12 ajoutés le 17 novembre.
Développement et recette du 17 novembre 2026 sur `mysite.localhost` uniquement.
Le catalogue du MCP principal et le serveur Articles séparé ne sont pas modifiés.

## Modèle vérifié dans la base DEV

L'image principale est `Item.image`. Les autres photos sont des documents `File`
rattachés à `Item` par `attached_to_name`. Elles ne nécessitent aucune nouvelle
table de galerie. `Documents produit IA` réutilise ces photos à la création du
dossier ; la sélection d'un dossier existant se règle avec `preparer_dossier_produit`.

Les dossiers sont des `Dossier Produit`, les versions des `Document Produit`.
Le champ HTML `Item.custom_documents_produit` affiche ces liens ; il ne constitue
pas un indicateur stocké d'existence d'une fiche. Une version de variante porte
`Document Produit.variante`, distinct de la fiche mère du dossier.

Dans `preparer_dossier_produit`, désigner par `valeurs.variante_modele` le nom exact du Document Produit
d’une variante cochée, en français et au statut Validé. Une chaîne vide désactive le modèle. La version choisie
guide la forme des autres variantes, titre et légendes compris. Chaque référence garde ses valeurs propres.
Avec un modèle, le contrôle refuse les nombres présents uniquement dans l’exemple ou dans la liste des options de la gamme.

La rédaction des variantes reçoit séparément les `consignes` enregistrées avec la version de la mère et les
`consignes_variantes` actuelles du dossier. Les chiffres fournis par l’entreprise dans ces deux champs comptent
comme données pour les variantes, même avec un modèle. Indiquer à quelles configurations ils s’appliquent.
Utiliser `consignes_variantes` pour compléter les règles sans modifier la mère.

La lecture `documents_produit(dossier)` indique la cause de chaque actualisation, l’action et le recours à l’IA.
Pour conserver une mère corrigée et actualiser les variantes déjà couvertes, utiliser
`lancer_document_produit(action="variantes")`. Ne choisir `forcer=1` dans le lot complet qu’après accord explicite.

Les nouveaux champs changent la signature du catalogue. Coordonner la migration avec les sessions ouvertes.
Une ancienne copie restée sur un schéma différent ne peut pas publier sur la source migrée.

Inventaire du 17 novembre : 1 245 articles dont 1 081 actifs ; 2 dossiers et une
fiche technique française validée avec PDF. Le comptage MCP des actifs retourne
1 080 sans fiche IA, dont 335 variantes. Services, modèles et ensembles sont
inclus dans le périmètre `tous`. Un PDF externe joint non classé est signalé
séparément ; il n'est jamais assimilé automatiquement à une fiche technique.

## Outils photos

- `images_article(code)` : image principale, fichiers joints accessibles, taille,
  confidentialité et version de l'article.
- `ajouter_images_article(code, images, principale?, appliquer=0, modifie_le?)` :
  1 à 20 images, JPG/PNG/WebP, 8 Mo chacune, 32 Mo par lot. Chaque entrée contient
  une seule source : `url` publique directe, `fichier` (identifiant File ou URL
  locale), ou `contenu_base64`. `nom` est facultatif. Un aperçu valide les images
  sans les enregistrer. `appliquer=1` les joint. `principale` choisit une position
  à partir de 1 ; son omission conserve la principale. Aucun fichier n'est retiré.
- `definir_image_principale(code, fichier, appliquer=0, modifie_le?)` : choisir une
  photo déjà jointe. La photo précédente reste attachée.

Les permissions natives de lecture/écriture Article et les droits File sont
vérifiés. Un fichier privé copié reste privé. Un même contenu est réutilisé sur
l'article, y compris les JPEG normalisés par le réglage EXIF de Frappe. Le lien
`attached_to_field=image` évite un doublon créé par le hook natif Attach Image.
Les images distantes sont vérifiées après téléchargement ; chaque redirection
est contrôlée et la connexion est épinglée à l'adresse IP publique validée.

Exemple d'ajout sans changement de principale :

```json
{"code":"CODE-ARTICLE","images":[{"url":"https://exemple.fr/vue-avant.jpg"},{"fichier":"/files/vue-arriere.jpg"}],"appliquer":0}
```

## Outils Documents produit IA

| Outil | Usage |
|---|---|
| `articles_sans_fiche_technique` | Totaux et pagination ; filtres texte, groupe et descendants, nature, langue, désactivés ; critère `fiche`, `pdf` ou `validee`. |
| `documents_produit` | Dossiers/versions par code ; préparation complète et coûts avec `dossier`. |
| `preparer_dossier_produit` | Régler le dossier. `plans` impose les rubriques, `consignes` guide la mère et le manuel, `consignes_variantes` complète les consignes de la mère pour les variantes et `mises_en_page` règle la présentation. |
| `lire_document_produit` | Contenu structuré d'une version à relire. |
| `corriger_document_produit` | Nouvelle version corrigée, sans écraser la source ; aperçu par défaut. |
| `lancer_document_produit` | Actions natives : fiche, manuel, les deux, traduction, PDF, validation, lecture des photos et fiches des variantes. |
| `generer_fiches_techniques` | Vérifier `travaux[].mere` à l’aperçu. Une réécriture de mère corrigée exige `forcer=1`, qui réécrit aussi les variantes demandées hors modèle. |
| `suivre_documents_produit` | État/progression de 1 à 50 dossiers, versions et liens PDF. |
| `telecharger_document_produit` | Le PDF lui-même, en ressource MCP, ou en morceaux base64 reconstituables par l'agent. |

Le comptage utilise les versions accessibles dans la langue demandée, sans
compter deux fois plusieurs versions. Une fiche de gamme ne compte pas comme
fiche propre de ses variantes. `fiche` accepte tout brouillon ou version validée ;
`pdf` exige une version avec PDF enregistré ; `validee` exige une version validée
avec PDF. Un PDF non classé joint à l'article apparaît dans `pdf_joints_a_examiner`.

La préparation utilise les contrôleurs natifs. Les tables `images`, `sources`
et `variantes` transmises remplacent leur sélection : relire le dossier avant
de modifier. Pour un dossier existant, `modifie_le` est obligatoire si des valeurs
sont changées. Un champ omis est conservé. Les droits sont revérifiés à l'exécution.

Les générations sont asynchrones dans la file `long`, après commit. Un travail
regroupe le parent et ses variantes demandées. Un dossier occupé est signalé,
sans lancer un deuxième travail. Les fiches à jour sont réutilisées ; `forcer=1`
demande une réécriture. `generer_pdf=1` est le défaut ; le moteur natif des
variantes compose toujours leurs PDF. Les résultats restent en **brouillon**.
Un échec conserve les versions déjà enregistrées et rend l'état **Échec** avec
le détail. Le service natif conserve ses sources, sa journalisation et son plafond
de dépense IA. Le MCP n'ajoute aucune tâche récurrente et ne publie pas de fiche.

Exemple de lot :

```json
{"codes":["CODE-PRODUIT","CODE-VARIANTE"],"generer_pdf":1,"appliquer":0}
```

Après contrôle de la sélection, `appliquer=1` lance les travaux. Utiliser les
identifiants de dossier retournés dans `suivre_documents_produit`. La validation
se demande explicitement via `lancer_document_produit`, avec les contrôles natifs
sur les points restant à vérifier.

## Activation DEV et vérifications

L'utilisateur a autorisé explicitement le 17 novembre les droits permanents du
compte `assistant.chatgpt@aquaworld.local`, uniquement sur DEV. La fonction
administrative `customization_app.configurer_medias_documents_dev.executer`
est limitée à `mysite.localhost`, `developer_mode=1`, `assistant_catalogue_dev=1`
et à un administrateur. Elle attribue `Assistant Articles` et le rôle dédié
`Medias Documents MCP DEV` :

- Item : lecture et écriture au niveau 0, sans création ni suppression.
- Brand : lecture seule.
- Format Fiche en lecture et création uniquement.
- Dossier Produit et Document Produit : lecture, création, écriture, sans suppression.

Les droits File préexistants sont conservés. Ces permissions donnent également
accès aux opérations REST natives correspondantes. Aucune migration ni permission
de production n'est appliquée automatiquement.

Depuis le 19 novembre 2026, `restore_prod_backup.sh` appelle
`customization_app.configurer_medias_documents_dev.retablir_apres_restauration`
après la migration et le rétablissement du compte API du bac à sable. Cette étape
réapplique les rôles Assistant ChatGPT, Assistant Articles et Medias Documents MCP
DEV au compte existant, ainsi que les permissions ci-dessus, sans changer sa clé.
Elle exige `mysite.localhost`, le mode développeur et un administrateur ; si
`assistant_catalogue_dev` est désactivé, elle laisse le catalogue désactivé et
ne change aucun droit. Les appels répétés ne dupliquent ni rôles ni permissions.

Pour rétablir ces droits sans restaurer la base :

```sh
bench --site mysite.localhost execute customization_app.configurer_medias_documents_dev.retablir_apres_restauration
```

```sh
# Depuis frappe-bench :
env/bin/python -m unittest customization_app.tests.test_assistant_medias_documents
env/bin/python apps/customization_app/customization_app/tests/check_medias_documents_dev.py
/workspace/development/mcp-dev-tunnel/dev-tunnel check
```

La recette utilise le vrai compte MCP lorsque les droits sont activés ; sinon,
elle utilise un compte temporaire annulé par rollback, sans modifier le compte
MCP. Tous les articles, fichiers, versions et utilisateurs de test sont annulés.
Les appels IA sont simulés ; les validations ERPNext et la composition PDF LaTeX
sont réelles. Les tests couvrent les photos multiples, doublons, confidentialité,
aperçus, versions concurrentes, permissions, comptage, variantes, regroupement,
relance sans nouvelle rédaction et conservation d'une version après échec PDF.

Résultat final du 17 novembre : **47 tests unitaires et 10 tests d'intégration DEV
réussis**, sous le compte réel du connecteur pour la recette finale.

Vérifications complémentaires réalisées : catalogue HTTP 0.8.0/79 outils,
identité et lectures depuis le compte MCP, aperçu HTTP du lot sans lancement,
worker `long` disponible. Les appels au fournisseur IA réel et un travail complet
dans la file Redis ne sont pas exercés par cette recette isolée.

Le serveur annonce immédiatement les outils ; une connexion ChatGPT qui conserve
un ancien catalogue doit être actualisée pour afficher les 11 nouveaux outils.
L'appel `moi` depuis le connecteur existant annonce déjà les 79 actions.

## Téléchargement du PDF — 0.8.1

`telecharger_document_produit(document)` récupère le PDF déjà généré de la version
exacte choisie, sans rédaction IA, nouvelle génération, validation ou publication.
Les informations retournées comprennent le produit ou la variante, le type de
document, la langue, le numéro de version, le statut réel, le nom du fichier,
sa taille et son empreinte SHA-256.

Le mode `fichier` renvoie une ressource MCP intégrée `application/pdf`, dont
`resource.blob` contient les octets encodés en base64. Le résumé textuel et
`structuredContent` contiennent uniquement les métadonnées ; les octets ne sont
pas dupliqués en texte. Le transport reconnaît un objet Python interne typé
`FichierMCP`, pas des clés fournies dans un document ou un résultat métier.
Le format respecte les [ressources intégrées MCP 2025-06-18](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/main/schema/2025-06-18/schema.ts).

Le client décide comment présenter la ressource. Si l'agent ne reçoit pas de
fichier directement exploitable, `mode="base64"` permet de lire des morceaux
(64 Ko par défaut, 256 Ko maximum), de décoder chaque morceau et d'enregistrer
le PDF avec les capacités de fichiers de son environnement. Il doit transmettre
`sha256_attendu` aux appels suivants, suivre `debut_suivant` et vérifier l'empreinte
du fichier final. Ne jamais afficher le base64 ni présenter l'URI `aquaworld://`
comme un lien web. Aucun lien public et aucun secret d'accès ne sont produits.

```json
{"document":"IDENTIFIANT-DOCUMENT-PRODUIT","mode":"fichier"}
```

Limites : 8 Mo en fichier intégré, 30 Mo par PDF dans le mode par morceaux. Un
document sans PDF invite à lancer d'abord l'action `pdf`. Un transfert commencé
sur un PDF régénéré est refusé en cas d'empreinte différente.

Le serveur vérifie les permissions du document, de son dossier et de son article,
puis exige un fichier local rattaché à cette version exacte. Le client ne peut
pas fournir de chemin de fichier ni d'URL arbitraire à télécharger. La lecture
est bornée, le contenu doit porter l'en-tête PDF et le statut reste inchangé.

Vérification finale 0.8.1 : **49 tests unitaires et 14 tests d'intégration DEV
réussis**. Le test HTTP `check_pdf_mcp_http_dev.py` crée un PDF synthétique privé,
le récupère par le compte MCP dans les deux modes, compare les octets et le
SHA-256, vérifie le refus 401 sans clé, puis supprime uniquement ses fixtures.
Ce test a réussi sur le serveur 0.8.1 qui annonce 80 outils. Aucun PDF métier
n'a été copié pour cette recette.

L'affichage natif de la pièce jointe dans ChatGPT reste à vérifier après
actualisation du catalogue de la connexion. La récupération du fichier par le
transport MCP HTTP et sa reconstruction par un agent sont vérifiées sur DEV.

## Pages et photos en lecture

Le transport `ImagesMCP` livre le résumé en texte et en JSON structuré, puis les
blocs `image` PNG ou JPEG dans l’ordre des légendes `images`. Il conserve ces blocs
sur la source publiée et dans la copie. Le budget de 7 Mio comprend le base64 et
le résumé. Tant que `debut_suivant` est renseigné, reprendre les mêmes arguments
avec cette valeur dans `debut` (première image à zéro).

## Formats de fiche

Après migration DEV, refaire la configuration DEV des médias pour ajouter la lecture et la création de
`Format Fiche`. Chaque révision est une insertion. Le compte ne peut ni modifier une version en place,
ni la supprimer, ni choisir le format par défaut dans les Réglages.

- `formats_fiche` liste les dernières versions actives. Donner `identifiant` pour une révision précise,
  puis `anciennes_versions=1` pour retrouver les fiches à revoir. Suivre `debut_suivant`.
- `enregistrer_format_fiche` prépare un format neuf ou dérivé de `document` validé. Pour le modifier, passer
  `precedente` et les nouvelles valeurs. Comparer les voisins signalés avant `appliquer=1`.
- `preparer_dossier_produit` accepte `valeurs.format_fiche` seul. Relire le détail, puis reprendre `modifie_le`
  avec `appliquer=1`. Contrôler `dossier_redaction.format_applique` et la conformité de chaque composition dans
  `apercu_fiche`. La lecture d’une version contrôle son propre format et son PDF enregistré.

Le circuit de lecture reste disponible sur la source. Une copie Articles ne transporte pas la bibliothèque.
L’écriture des formats par le connecteur dépend du routage direct des fiches du travail n° 137.
Ne jamais classer une écriture comme lecture pour la faire passer dans le connecteur.
