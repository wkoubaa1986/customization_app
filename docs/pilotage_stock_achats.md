# Pilotage stock & achats

Page Desk `/app/pilotage-stock-achats`, raccourci dans l’espace **Stock**, après **Stock par entrepôt**.

## Accès et actions

Le rôle **Pilotage stock achats** protège la page et chaque méthode de son API. Le patch
`attribuer_role_pilotage_stock_achats`, enregistré dans `patches.txt`, l’attribue une fois
à Sadok Bouziri (`sadokaquaworld@gmail.com`), Hedi ibidhii (`hedi.ibidhi@gmail.com`),
Wassim Koubaa (`koubaawassim@gmail.com`) et Nejib Koubaa (`aquaworld.servicing@gmail.com`).
Il complète l’installation initiale `ensure_pilotage_stock_achats`, y compris si le rôle
existe déjà. Les comptes absents, désactivés ou sans accès Desk sont ignorés ; aucun
compte n’est créé ni réactivé. Les rôles déjà attribués aux autres comptes sont conservés.
Une révocation après ce patch ponctuel n’est pas annulée lors des migrations suivantes.
Administrator conserve son accès technique.
Le rôle n’ajoute aucun pouvoir de validation de BL, de transfert ou d’achat.
L’autorisation du chatbot **Stock & achats** reste distincte : ce patch donne à Néjib
l’accès à la page Pilotage, pas à l’assistant réservé à Hedhi, Wassim et Sadok.

La lecture ne crée aucun document métier. Les réglages de prévention enregistrent une
**Regle Pilotage Stock**, pour un couple article / entrepôt, avec l’autorisation native de
modifier l’article. Le suivi import permet également à Wassim et Administrator d’enregistrer
un **Arrivage Import Pilotage**. Ces deux réglages ne déclenchent aucun achat, transfert,
mouvement de stock ou réapprovisionnement automatique ERPNext.
Les opérations s’effectuent dans Stock par entrepôt, Transformation d’articles, Zones & sorties
d’articles et les documents natifs. Le lien vers Stock conserve l’article et l’entrepôt,
y compris lorsque cette page est déjà ouverte.

## Périmètre

- Articles suivis en stock, hors parents de bundles : quantités physiques et engagements.
- Bases de variantes marquées comme suivies en stock : incluses dans le stock physique et les
  composants des bundles, même si `has_variants=1`. C’est notamment le cas des bases AP-C et AP-M.
- Bundles actifs dont le parent existe et est actif : capacités calculées par entrepôt.
- Prestations et autres articles non stockés : comptés séparément, sans fausse alerte de rupture.
- Stock défectueux : exclu du disponible opérationnel et des propositions d’approvisionnement.

La matrice comprend les règles explicites, stocks cibles existants, sorties principales,
stocks non nuls, consommations récentes, engagements et réceptions attendues. Ainsi une référence
attendue sans ligne Bin apparaît à zéro, sans supposer que tous les articles doivent être présents
dans tous les véhicules. Les stocks négatifs ou articles désactivés encore présents nécessitent
une vérification.

Pour le **Hall**, les recommandations portent uniquement sur les articles dont la sortie principale
est le Hall, ou ayant une règle de pilotage ou un stock cible explicite pour le Hall. Une zone de
rangement Hall ne suffit pas à définir cet assortiment. Un article affecté au Hall est attendu même
sans consommation récente : son stock nul est signalé comme une rupture physique, sans inventer de
quantité à acheter ni de délai.

Les soldes et mouvements hors assortiment Hall restent visibles dans la matrice avec leur mention
d’affectation. Ils ne déclenchent aucune proposition de réassort Hall. Les commandes ponctuelles et
stocks négatifs correspondants restent dans les contrôles ; leur entrepôt effectif doit être vérifié.
Un surplus réel hors assortiment reste utilisable comme source d’un transfert autorisé. Pour suivre
durablement un article au Hall sans changer sa sortie principale, une règle explicite peut être ajoutée.

## Analyse et photos

L’onglet **Analyse** ouvre le tableau de bord avec trois graphiques liés aux filtres :

- Répartition des statuts par entrepôt : chaque couple article / entrepôt compte une fois, sans
  additionner des quantités d’unités différentes. Un clic ouvre les lignes du segment choisi.
- Couvertures les plus courtes : couverture du disponible en jours, comparée au délai fournisseur
  lorsqu’il est renseigné. Sans consommation nette, la couverture reste indéterminée ; sans délai,
  aucun repère de livraison immédiate n’est inventé. Un clic ouvre le détail de l’article.
- Composants critiques partagés : nombre d’ensembles actifs distincts consommant positivement chaque
  composant. Les reprises négatives ne comptent pas. Un article présent dans plusieurs entrepôts
  n’apparaît qu’une fois, avec sa situation la plus urgente dans le périmètre filtré. Il s’agit de
  l’impact potentiel sur le catalogue, pas d’un nombre de commandes bloquées ni de capacités à sommer.

Les priorités, compteurs et graphiques de réassort respectent l’assortiment Hall. La matrice conserve
les stocks observés hors assortiment. Les filtres entrepôt, famille, recherche et statut permettent
de passer du graphique aux lignes correspondantes.
Le filtre Famille reprend l’ordre et les niveaux de l’arborescence Item Group. Choisir une famille
parente inclut ses sous-familles dans toutes les vues, y compris les ensembles et achats en cours.

Les vignettes utilisent la photo enregistrée sur l’article, y compris pour les ensembles et leurs
composants. En l’absence de photo propre, celle du modèle de variante peut être reprise avec une
mention explicite. Aucune image n’est déduite du nom ni générée. Les photos se chargent à la demande,
s’agrandissent au clic et affichent un emplacement neutre si le fichier manque ou ne peut être chargé.

## Calculs

Toutes les quantités utilisent l’unité de stock de l’article. Aucun total mélange des unités
différentes. Les vues et compteurs utilisent les mêmes lignes filtrées.

La consommation est calculée sur 30, 90 ou 180 jours à partir des mouvements de stock non annulés :
sorties commerciales nettes des retours et consommations des transformations, fabrications et
sorties de matières. Les transferts internes et rapprochements d’inventaire sont exclus. Les
composants de bundles sont déjà présents dans les mouvements : ils ne sont pas ajoutés une seconde fois.

Le disponible du pilotage protège les reliquats des **commandes datées à partir du 01/01/2026**
(`Sales Order.transaction_date`, borne incluse), les BL en attente du même périmètre non couverts,
et les réservations de production / sous-traitance. L’échéance de livraison ne détermine pas cette
sélection : une commande de 2025 replanifiée en 2026 reste exclue.

L’engagé est la **quantité restant à livrer**, pas seulement la liste des commandes sans BL.
Une commande de 10 avec 6 livrés garde un engagement de 4. Un BL brouillon ne vaut pas livraison ;
un BL validé agit déjà sur le reliquat natif et n’est pas soustrait une deuxième fois. Les commandes
clôturées, annulées, suspendues, entièrement livrées et livrées directement par le fournisseur sont exclues.

Les BL en attente sont datés depuis le 01/01/2026. Lorsqu’ils sont liés à une commande, celle-ci doit
également être datée depuis cette borne : un BL récent ne réintroduit pas une ancienne commande sous
forme de supplément. Un BL sans commande peut protéger son propre besoin de préparation.

Le libellé **Engagé** ouvre, au clic, le détail à jour pour cet article et cet entrepôt. La fenêtre
rapproche stock physique, total engagé et disponible, puis montre les commandes encore à livrer,
les besoins de composants d’ensembles et les éventuels BL en attente non couverts. Chaque référence
de document est ouvrable dans son écran natif, avec les permissions habituelles. Les commandes avant
2026 ou sans date sont consultables dans une section repliée **Anciennes commandes exclues du total**.
Le filtre ne ferme ni ne modifie aucune commande et ne change aucune réservation ERPNext : le disponible
du pilotage peut donc différer du disponible natif. Le périmètre est rappelé sur la page et dans la fenêtre.

Un supplément de plusieurs BL regroupés reste présenté avec toutes ses références, sans ventilation
inventée entre documents. Les réservations de production, sous-traitance ou planification dont seule
la quantité agrégée est disponible sont identifiées comme telles. Les reprises d’échange attendues
restent séparées du total engagé. Les lignes expliquent exactement la quantité engagée affichée dans
la fenêtre ; si les chiffres ont changé depuis le chargement de la liste, celle-ci peut être actualisée.
La méthode `get_commitments` est protégée par le même rôle et ne modifie aucun document.

La projection par date distingue ces engagements de la consommation estimée : le besoin cumulé
retient le maximum entre cadence estimée et commandes dues, sans additionner les deux.
Une couverture sans consommation connue et une date d’achat sans délai connu restent indéterminées.
Les réceptions attendues sont les reliquats des commandes fournisseurs validées, convertis en unité
de stock. Les réceptions en retard ou sans date exigent une confirmation de date et ne sont pas
présumées disponibles à temps ; leurs quantités commandées doivent rester visibles pour éviter
les achats en double.

La règle dédiée définit minimum, cible, sécurité, délai et couverture cible. À défaut, le tableau
reprend les stocks cibles et seuils existants lorsqu’ils sont disponibles. Le délai zéro signifie
**inconnu**, pas livraison immédiate. Une quantité de sécurité n’est jamais inventée.

En l’absence de règle, de stock cible et de seuil d’entrepôt explicites, les articles consommés
reçoivent un **seuil historique indicatif** : consommation nette moyenne par jour × horizon d’alerte.
L’horizon est réglable à 7, 14, 30 ou 60 jours, avec 14 jours sélectionnés au départ ; c’est une
politique de prévention visible et modifiable, pas un délai fournisseur déduit. Le seuil est arrondi
vers le haut pour les unités entières. Un disponible inférieur est critique ; un stock physique nul
reste une rupture. Sans consommation positive, aucun seuil n’est inventé. Les règles explicites,
y compris une cible nulle, gardent la priorité. Aucune règle n’est enregistrée automatiquement.

Le besoin proposé complète ce seuil indicatif après déduction des engagements et des achats déjà
ouverts. Les dates de commande restent indéterminées sans délai fournisseur connu. Les surplus
proposés pour un transfert protègent aussi le seuil historique de la source.

Une proposition de transfert respecte les trajets autorisés et protège les engagements et le
niveau de stock de la source. Une transformation proposée doit protéger ses composants. Les
propositions sont indépendantes : leur affichage ne réserve aucune quantité et plusieurs actions
utilisant le même stock doivent être arbitrées dans les outils opérationnels.

## Ensembles

L’onglet ouvre une vue **par modèle**, dans l’ordre des familles et de leurs sous-familles.
Le regroupement utilise le lien natif `Item.variant_of`, jamais une ressemblance de codes.
Chaque modèle affiche sa photo et les nombres de variantes **réalisables, bloquées et à vérifier**
dans chaque entrepôt. Les bundles sans modèle valide restent des ensembles autonomes.
Un modèle stocké tel que AP-C+ conserve son stock physique distinct des capacités de ses variantes.

Un clic sur le modèle ou sur son résumé d’entrepôt ouvre ses variantes. Les attributs natifs
(membrane, filtration, mixage, etc.) remplacent la répétition du nom complet ; la photo, le code,
la capacité isolée et le détail des composants restent accessibles. Le sélecteur local d’entrepôt
respecte le filtre général. Recherche, famille et état général continuent à s’appliquer ; le filtre
local **Toutes / Réalisables / Bloquées / À vérifier** affine la liste. Une variante est réalisable
dès qu’un exemplaire peut être préparé. Une capacité inconnue reste « — », sans être assimilée à zéro.

Le bloc **Composants qui bloquent les variantes** compte les variantes distinctes à capacité nulle
dans l’entrepôt examiné, pour chaque composant insuffisant. Les compositions invalides et les reprises
futures sont exclues de ce décompte. « Seul composant manquant » indique que les autres composants
permettent déjà un exemplaire de cette variante ; il ne prédit pas un nombre d’ensembles simultanés.
Un clic sur le nombre de variantes filtre leur liste, avec un bouton explicite pour effacer ce filtre.
Le disponible du composant et son détail de stock et d’engagements restent consultables.
Ces nombres de variantes ne sont ni additionnés entre entrepôts ni convertis en quantités à acheter.
Au Hall, les capacités restent indicatives et ne définissent pas l’assortiment à réapprovisionner.

La capacité isolée d’un ensemble est le minimum, arrondi à l’entier inférieur, des rapports
`disponible composant / quantité nécessaire`. Les composants répétés dans la composition sont cumulés.
Les capacités ne sont additionnables ni entre bundles ni au stock physique. Un composant absent,
désactivé, non stocké, imbriqué ou de quantité invalide produit une anomalie de composition, pas une
capacité vendable. Pour les ensembles d’échange, les quantités négatives désignent les reprises :
elles ne contribuent jamais au disponible avant réception. La capacité est limitée aux composants
positifs à sortir ; la reprise reste à contrôler dans le parcours BL d’échange.
Le stock défectueux ne contribue pas à ce calcul.

La vue compare chaque entrepôt séparément. La préparation d’un document doit conserver son entrepôt
effectif : les composants peuvent hériter du stock de la ligne de bundle, et les règles Aramex
continuent de s’appliquer. Aucun changement automatique de sortie principale n’est effectué.

## Import et achat local

L’onglet **Import & achat local** charge à la demande une synthèse logistique de
**Liste Commande Import**. Il reprend les articles physiques, les quantités retenues et
leur répartition par conteneur. Une date de conteneur est une **date de départ**, jamais
une date d’arrivée. Les articles libres, unités sans conversion, compositions non physiques,
répartitions incohérentes et articles additionnels non rapprochés restent à vérifier.
Les prix, réponses du fournisseur et notes de négociation ne sont pas exposés dans cette vue.

La colonne **Stock actuel · total** cumule le physique, l’engagé et le disponible de tous
les entrepôts actifs de la société, **hors défectueux**, y compris le Hall et les véhicules.
Les valeurs négatives sont conservées et affichées en rouge. La simulation reprend ce
même périmètre pour les engagements depuis le 01/01/2026, les protections de production,
la consommation, les seuils des assortiments suivis et les réceptions rapprochées. Un seul
besoin local est présenté par article, même si ses imports ont plusieurs destinations.
L’**Achat local estimé** est arrondi à l’unité de stock entière supérieure (`ceil`) :
0,1 pièce donne 1 pièce, 3,5 pièces donnent 4 pièces. Cet arrondi s’applique aussi
au détail et à la courbe, même si l’unité ERPNext autorise les décimales.
Le filtre entrepôt sélectionne les destinations d’import renseignées sans réduire le stock
global. Le détail de simulation contient la décomposition par entrepôt et le total.
Cette estimation suppose le stock mobilisable entre les entrepôts ; son acheminement reste
à organiser. Un transfert proposé n’ajoute donc aucun stock au total déjà consolidé.

Le **Suivi des arrivages** regroupe les conteneurs sous leur liste import et affiche le nom
du fournisseur, la date et l’état de la liste. Son résumé distingue les conteneurs planifiés
(y compris vides), les références articles, les lignes LCI et les lots répartis : une ligne
peut alimenter plusieurs conteneurs. Le nombre de suivis renseignés et les lignes avec un
reste non réparti restent visibles. Les conteneurs sont classés par numéro, puis vient
**Non réparti**. Chaque conteneur précise les départs, les disponibilités magasin,
les destinations et les états de suivi ; les dates multiples et informations manquantes
restent explicites. Le fournisseur est consultable par les membres du pilotage sans donner
accès à la liste commerciale ni aux autres informations de sa fiche.

Un **Arrivage Import Pilotage** identifie une ligne source et un conteneur de façon stable.
Le suivi précise l’état logistique, la destination, la quantité confirmée, la quantité reçue
au suivi et la **date de disponibilité au magasin**, après transport et douane.
Wassim et Administrator peuvent renseigner ces suivis ; les autres membres du rôle de
pilotage les consultent. Cette autorisation ne donne pas accès à la liste commerciale complète.
Dans **Suivi des arrivages**, le bouton **Confirmer l’arrivée du conteneur** porte la saisie
au niveau du conteneur : destination, état logistique, arrivée estimée au port facultative
et disponibilité prévue au magasin. **Modifier l’arrivée du conteneur** permet ensuite
de replanifier en une fois les articles nouveaux et déjà suivis. Le suivi commun est conservé
dans **Conteneur Import Pilotage**. Les quantités et réceptions déjà saisies sur les lignes
restent conservées ; les nouvelles lignes physiques utilisent chacune leur quantité prévue
lors de la confirmation. Les lots terminés ne sont pas rouverts. Les ensembles non stockés
et lignes à rapprocher partagent les dates logistiques, sans créer de stock futur implicite.
Les ajustements particuliers restent accessibles par **Ajuster cet article**.

La case **Inclure ce conteneur dans l’analyse** permet de le retirer du calcul sans annuler
ni supprimer son suivi. Une sauvegarde vérifie la version du plan et de ses suivis ; une
modification ultérieure du contenu ou d’un suivi article impose une revalidation du
conteneur avant de reprendre ses projections. Aucun achat ni mouvement de stock n’est créé.

Sans confirmation, date ou destination exploitable, les listes restent des intentions.
Une destination d’import inconnue ne limite pas le stock au Magasin et ne confirme aucun
arrivage. Aucun zéro d’achat local n’est inventé lorsque la projection est indéterminée.
La mention **Réceptionné au suivi** est logistique : l’entrée physique continue à se faire
dans les documents ERP de réception habituels.

La liaison facultative à une **ligne de commande fournisseur** est explicite. Le même lot
n’est jamais additionné à cette commande. Les quantités sont dans l’unité de stock, et le
reliquat natif borne les lots restants. Si une réception partielle réduit le reliquat PO sans
permettre de savoir quel conteneur est arrivé, les dates des lots sont suspendues jusqu’au
rapprochement du suivi. Un reliquat non réparti reste visible sans réception datée présumée.
Lorsqu’un import sans liaison croise une commande ouverte pour le même article et le même
entrepôt, il doit être rapproché avant d’être compté séparément. Les listes annulées ou
lignes abandonnées, imports réceptionnés et dates dépassées ne créent aucune entrée future.

Le besoin de **dépannage local** est distinct du besoin d’achat global. La demande datée
reprend le périmètre des engagements du pilotage (commandes depuis le 01/01/2026, BL
dédupliqués, protections de production) et la cadence historique sans les additionner deux
fois. Le calcul cherche le plus grand manque sous le minimum/sécurité explicitement défini,
sur toute la période jusqu’au dernier import daté. Il vérifie le stock **avant et après**
chaque réception : une grande réception finale ne masque pas une rupture qui la précède.
Les imports et achats attendus sont utilisables après la demande du jour dans cette
convention prudente. La quantité locale est arrondie vers le haut à l’unité nécessaire.

La simulation décale les imports confirmés de **0, 7 ou 14 jours** ; elle ne rend pas fiable
une date déjà dépassée. Le délai local vide signifie inconnu : la quantité est présentée
avec une hypothèse explicite de disponibilité immédiate, sans inventer de date de commande.
Le délai local 0 signifie disponibilité immédiate connue ; un délai positif rend visibles
les jours encore non couverts avant son arrivée et la date limite de commande.
L’horizon maximal est de 730 jours ; au-delà, le besoin reste indéterminé.

Exemple de convention : stock0, cadence2/jour, sécurité5, import100 après20 jours de
demande, aucune autre réception :45 pièces locales ; avec7 jours de retard :59.
Ces scénarios n’enregistrent ni commande, ni réservation, ni modification d’ETA.
Les transferts ou transformations suggérés sont affichés mais ne sont pas déduits du
besoin comme s’ils étaient déjà réalisés. L’assortiment Hall reste prioritaire.

Le détail montre les courbes avec et sans achat local, les arrivages pris en compte et les
capacités isolées des bundles à l’horizon. Les autres composants suivent leur propre
demande et leurs réceptions datées. La simulation ajoute **un seul achat du composant**,
jamais une quantité par variante ; les capacités restent non additionnables.

## Installation et vérification

Sur un site où `customization_app` est installé :

1. Déployer le code puis exécuter `bench --site <site-production> migrate`.
2. La migration synchronise la page et ses DocTypes, puis exécute une fois
   `customization_app.patches.attribuer_role_pilotage_stock_achats` pour créer le rôle
   si nécessaire et l’attribuer aux quatre comptes actifs, sans doublon.
3. Le hook `ensure_pilotage_stock_achats`, inscrit dans `after_migrate`, ajoute ou
   restaure le raccourci **Pilotage stock & achats** dans **Stock** après la
   synchronisation des workspaces. Les caches de permissions sont vidés.
4. Recharger la session des quatre utilisateurs et vérifier le raccourci Stock
   ainsi que l’accès direct à `/app/pilotage-stock-achats`.

Le patch conserve les autres raccourcis et les personnalisations du workspace. Son enregistrement
n’exporte pas le workspace Stock dans le dépôt standard ERPNext.

Les tests de `test_pilotage_stock` couvrent les calculs, les contrôles serveur, l’assortiment Hall,
la provenance des photos et l’impact des composants, sans conserver de paramètres ni mouvements
d’essai. La recette navigateur `check_pilotage_stock_ui_dev.py` est réservée à `mysite.localhost`
en mode développeur et utilise une session temporaire supprimée à la fin. Elle contrôle les parcours
de navigation, graphiques et photos, ainsi que l’affichage mobile et sombre, sans enregistrer de règle
ni créer d’opération de stock ou d’achat.
Les tests `test_pilotage_import_calcul`, `test_pilotage_import` et
`test_pilotage_import_sources` vérifient les scénarios datés, les rapprochements PO,
les conversions, les droits et les sauvegardes de suivi (fixtures annulées).
La recette `check_pilotage_import_ui_dev.py` vérifie l’onglet, les accès, les
simulations et les formulaires sans confirmer d’arrivage réel.
