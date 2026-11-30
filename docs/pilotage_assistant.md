# Assistant Stock & achats

Un même chatbot flottant accompagne les outils de stock et d’achats. Il explique
les données des moteurs existants, propose des liens directs, signale des pièces
à traiter et peut préparer une opération demandée par l’utilisateur.

## Accès réservé

L’assistant est réservé strictement à ces trois comptes :

| Utilisateur | Compte autorisé |
| --- | --- |
| Hedhi | `hedi.ibidhi@gmail.com` |
| Wassim | `koubaawassim@gmail.com` |
| Sadok | `sadokaquaworld@gmail.com` |

Aucun autre compte n’y accède, y compris **Administrator** et les autres
**System Manager**. La restriction s’applique à l’affichage du widget et aux
points d’entrée serveur : statut, questions, rappels, confirmations et abandon
des propositions, y compris les anciennes entrées du pilotage. Les rôles de
stock ou d’achat ne suffisent pas à ouvrir l’assistant.

L’autorisation d’utiliser l’assistant ne donne aucun droit métier supplémentaire.
Chacun des trois comptes conserve ses permissions natives sur les pages,
documents, entrepôts, montants et opérations. Les données et actions proposées
peuvent donc différer entre Hedhi, Wassim et Sadok. Aucun rôle n’est ajouté et
l’accès aux outils métier en dehors de l’assistant reste inchangé.

## Fonctions en bref

- Expliquer le stock, les mouvements, les écarts d’inventaire, les vérifications
  enregistrées, les besoins d’achat local et les analyses de famille existantes.
- Simuler une transformation et expliquer ses quantités et avertissements.
- Repérer une sélection de pièces à traiter : achats capturés, brouillons,
  réceptions, factures, inventaires, vérifications et transferts.
- Préparer une opération demandée avec récapitulatif et confirmation explicite,
  dans les limites des droits natifs ; les achats ouvrent un brouillon à vérifier.
- Ouvrir les écrans et documents autorisés par des liens directs, et consulter
  le coût estimé des réponses et le suivi mensuel de consommation.

Les prix et marges d’**Analyse Articles** restent réservés à Wassim. Le chatbot
ne les rend accessibles ni à Hedhi ni à Sadok.

## Écrans et contexte

Pour ces trois comptes, selon leurs droits natifs, le widget apparaît dans **Pilotage stock & achats**, **Stock par entrepôt**,
**Transformation d’articles**, **Analyse Articles** et **Caisse journalière**
(pour les achats uniquement). Il accompagne aussi les formulaires **Purchase
Order**, **Purchase Receipt**, **Purchase Invoice**, **Facture Achat a Saisir**,
**Verification Stock**, **Inventaire Magasin**, **Analyse Famille Stock** et les
fiches **Item** qui gèrent du stock. Il disparaît sur les autres écrans, notamment
les workspaces généraux et les outils Studio et Documents produit.

Le contexte suit l’écran chargé, l’onglet, l’article ou la pièce sélectionnés et
les filtres disponibles : recherche, famille, entrepôt, dates, sens des mouvements
et filtres de stock combinés. Ces sélections sont vérifiées côté serveur. Les
quantités d’une transformation ou d’une commande doivent être précisées ; le
chatbot ne lit pas les valeurs d’un formulaire non enregistré pour les exécuter.
Dans la caisse, aucun solde, paiement ou contenu de vente n’est récupéré par
l’adaptateur du widget.

Le panneau reste fermé au chargement et se réduit à chaque changement de page.
Un clic sur le bouton **Stock & achats** ouvre la discussion, sans appel IA.
**Envoyer** ou une question proposée déclenche la réponse. **Explique cet
article**, **Explique cette simulation**, **Aide sur ce conteneur** et
**Guide-moi** préparent un message contextualisé à vérifier puis envoyer.

Le panneau reprend la présentation du chatbot Documents produit IA : en-tête
turquoise compact, **Nouvelle discussion** dans l’en-tête, croix pour réduire,
bulles utilisateur turquoise et réponses avec liens directs. La conversation
occupe l’espace central ; les coûts et la saisie restent en bas, avec **Envoyer**
à côté du message. La saisie grandit sur plusieurs lignes sans masquer le bouton.
Le panneau de 440 × 660 px s’adapte aux petites fenêtres.

La discussion, le brouillon de message et la position du panneau
restent communs pendant la navigation dans le même onglet du navigateur. Cette
mémoire d’affichage n’est pas une conversation persistante en base : recharger
complètement la page ou fermer l’onglet la réinitialise. Les traces techniques et
les coûts restent gérés séparément par le journal IA. **Nouvelle discussion**
efface l’historique d’affichage et le brouillon. Changer d’écran abandonne la
sélection précédente, sans effacer la conversation ; **Revenir à l’écran actuel**
permet aussi de quitter une sélection précise.

Pour déplacer le panneau, faire glisser son en-tête à la souris ou au doigt.
Quand il est réduit, faire glisser directement le bouton **Stock & achats** :
un glissement le déplace sans ouvrir la discussion, un clic simple la rouvre.
Le bouton réduit peut aussi être déplacé avec les flèches au clavier ; Début
(Home) rétablit sa position initiale. Il reste dans la fenêtre après
redimensionnement. Un double-clic sur l’en-tête
rétablit sa position initiale. Au clavier : Tab pour sélectionner l’en-tête,
flèches pour le déplacer et Début (Home) pour le replacer. Le panneau se réduit
avant d’ouvrir un formulaire ou une boîte de dialogue native.

## Explications, liens et rappels

L’assistant peut consulter le stock par entrepôt, les entrées et sorties, les
vérifications de stock enregistrées, les écarts d’inventaire, les analyses de
famille existantes, les simulations de transformation et les pièces d’achat.
Le pilotage conserve ses calculs de besoin, ses filtres de famille et de
recherche, ainsi que les imports consolidés hors entrepôts défectueux. Une
quantité inconnue reste inconnue ; un écart ne prouve pas une perte. Les résultats
sont bornés et les limites de la sélection sont explicites.

Les valorisations, prix et marges d’**Analyse Articles** conservent leur accès
dédié à Wassim ; ils ne deviennent accessibles ni à Hedhi ni à Sadok par le chatbot.
Les liens vers les écrans, articles et pièces utilisent une liste fermée de
destinations. Le HTML et les adresses libres d’une réponse ne sont pas exécutés.
Les liens du pilotage conservent l’onglet visé et, pour une simulation, l’article.
Les noms d’écrans cités dans une réponse sont cliquables, y compris **Pilotage
stock & achats**, **Stock par entrepôt** et les onglets comme **Réglages**.
Les liens manquants vers les écrans connus sont complétés après contrôle des
droits, sans lancer une analyse supplémentaire. Les liens de simulation ou de
document restent soumis aux vérifications de leurs données.

**À traiter** est une lecture sans IA : son affichage et son actualisation ne
consomment aucun appel au modèle. Il montre une **sélection de pièces à traiter**
parmi les documents accessibles : captures encore à saisir, brouillons, réceptions
à vérifier, factures à préparer, inventaires ou vérifications ouverts et transferts
à l’étape autorisée. Le nombre est celui de la sélection affichée, pas un total
global. **Ouvrir la fiche** ouvre la pièce ; **Guide-moi** prépare une question sur celle-ci.
Seules les pièces datées du **01/08/2026 inclus** ou après sont retenues : date
prévue des vérifications, date d’inventaire, date comptable des transferts,
réceptions et factures, date de commande ou date de la pièce capturée en caisse.
La création ou la dernière modification ne remplace pas cette date. Une pièce
sans date exploitable est exclue ; une pièce liée plus ancienne l’est également.
Chaque rappel identifie la pièce par son type et sa référence. Une vérification
précise le stock, l’employé, le responsable et la date prévue ; un achat indique
le fournisseur, la date et les références fournisseur disponibles ; un transfert
indique le départ et la destination. Les noms liés sont lus selon les droits du
compte ; à défaut, la référence déjà présente sur la pièce reste affichée.
La liste défile dans la zone de conversation : la saisie et **Envoyer** restent
visibles en bas du widget. **Guide-moi** ou l’envoi d’une question referme la liste
pour revenir à la discussion.

Une facture jamais capturée ne peut pas être détectée. Une pièce liée inaccessible
ne permet pas de conclure qu’une facture manque. Le rappel distingue capture,
commande, réception validée et facture, et tient compte des pièces déjà liées pour
éviter de proposer une seconde réception. Une lecture indisponible est signalée ;
elle ne devient pas un état « rien à traiter ».

**Achat sans facture** (30/11/2026) : sur une commande d’achat validée et entièrement
réceptionnée, le bouton **🧾 Achat sans facture** dit qu’aucune facture fournisseur ne
viendra. La commande est marquée et fermée avec ses réceptions validées non facturées :
elles ne sont plus « à facturer » et ne reviennent plus dans les rappels, même rouvertes
à la main. Aucune écriture comptable ni mouvement de stock n’est passé. **↩ Remettre à
facturer** rouvre la commande et les réceptions que le bouton avait fermées. Une commande
pas encore entièrement réceptionnée est refusée : le stock doit d’abord entrer.

Depuis la caisse, le guide utilise les libellés réels : **Facture d’achat** pour
la marchandise ; **Dépense avec facture** puis **En partie achat (articles en
stock)** pour une pièce mixte ; **Seulement dépense** pour la dépense seule.
**Achats BL** et **Rattacher des BL** servent aux factures couvrant des BL existants.
Le paiement réel, la réception des marchandises et la saisie de facture sont des
étapes distinctes. « Pas payé » ne signifie pas « non reçu » ou « non saisi ».

Exemple pour Hedhi : depuis **Stock par entrepôt**, demander « Explique les sorties
de cet article sur la période affichée ». Dans **À traiter**, choisir une pièce
puis **Guide-moi**, vérifier le message et l’envoyer. Demander ensuite de préparer
la réception depuis sa commande ou la facture depuis sa réception. Vérifier le
récapitulatif, puis poursuivre sur le formulaire natif autorisé. Ce parcours ne
lui ouvre pas l’analyse de marges réservée à Wassim.

## Opérations accompagnées

Une explication n’enregistre rien. Une préparation explicitement demandée affiche
un récapitulatif, les valeurs avant/après et un bouton de confirmation. Un « oui »
écrit dans la discussion ne confirme pas l’opération. La proposition exacte est
conservée côté serveur avec l’utilisateur, une durée de validité et les versions
des sources ; une source modifiée impose une nouvelle préparation.

- Les commandes fournisseur, réceptions et factures préparées ouvrent un
  **brouillon à vérifier**, non enregistré. Prix, taxes, quantités restantes,
  enregistrement et soumission restent dans ERPNext. Réouvrir le document préparé
  retrouve le même brouillon, ou le document sauvegardé par la suite.
- Les captures de caisse ouvrent leur parcours ou reprennent leur pièce liée.
  Ouvrir l’inventaire conduit au comptage natif ; aucune quantité n’est inventée.
- Les transferts et transformations confirmés utilisent les services métier
  existants, leurs contrôles de stock et leur double validation lorsqu’elle est
  requise. Ils peuvent donc effectuer un mouvement réel après confirmation.
- Une nouvelle analyse de famille nécessite une demande puis une confirmation :
  elle crée une analyse native sans appel IA supplémentaire. Lire une analyse
  existante ne crée pas de nouvelle fiche.
- Dans l’assistant, les changements de suivi des conteneurs sont réservés à
  **Wassim** et passent par les validations du suivi. Administrator ne peut pas
  utiliser l’assistant ; ses droits dans le suivi natif restent inchangés.
  Le suivi logistique ne constitue ni une réception de stock ni une commande
  fournisseur.

Les actions possibles dépendent du compte et sont revérifiées à confirmation.
Les paiements, annulations et corrections comptables restent dans leurs circuits
natifs. Une confirmation qui se termine après un changement d’écran conserve son
reçu et son bouton d’ouverture ; elle ne déplace pas tardivement l’utilisateur.

## Coûts et réglages

Chaque question utilise un à trois appels du modèle et au maximum quatre lectures
outillées. Le coût affiché sous sa réponse agrège ces appels. Les montants estimés
connus et les réservations provisoires restent distingués, même lorsqu’une seule
réponse en contient des deux types. Les métadonnées absentes sont indiquées comme
indisponibles, jamais assimilées à zéro.

Le bouton **Coûts** montre le cumul mensuel. Parmi les trois comptes autorisés,
un lecteur voit son périmètre personnel ; un compte ayant le rôle **System
Manager** voit le cumul global de cet assistant et son plafond. Les liens vers le journal et les réglages n’apparaissent que s’ils sont
autorisés. Les rappels, liens, navigation et préparation du texte avec **Guide-moi**
ne déclenchent pas de modèle.

Le document **Assistant Pilotage Reglages** conserve son nom technique et ses
réglages pour l’assistant commun. Valeurs initiales : désactivé à sa création,
modèle dédié `gpt-6-luna`, plafond mensuel 5 USD, 30 questions par utilisateur et
par heure, 100 par jour. Le plafond global d’**Aquaworld IA Reglages**, lorsqu’il
est défini, s’applique également. Aucun courriel n’est envoyé par ce contrôle.

Chaque appel réserve 0,01 USD avant envoi. Les compteurs connus remplacent cette
réservation ; si les compteurs ou la finalisation manquent, la réservation reste
identifiée et comptée comme provisoire. L’impossibilité de réserver empêche
l’appel. La clé OpenAI reste côté serveur et le modèle des autres outils IA ne
change pas. Une question est limitée à 1 200 caractères ; seuls les six derniers
messages, bornés à 2 000 caractères chacun, sont transmis avec elle.

## Vérification

Depuis `frappe-bench`, les tests isolés utilisent des données et réponses IA
simulées ; ils ne nécessitent aucun appel facturé :

```sh
env/bin/python -m unittest \
  customization_app.tests.test_stock_achats_assistant \
  customization_app.tests.test_stock_achats_assistant_tools \
  customization_app.tests.test_stock_achats_assistant_actions \
  customization_app.tests.test_pilotage_assistant \
  customization_app.tests.test_pilotage_assistant_actions \
  customization_app.tests.test_pilotage_assistant_screen \
  customization_app.tests.test_pilotage_assistant_couts
node --test \
  apps/customization_app/customization_app/tests/check_stock_achats_assistant.js \
  apps/customization_app/customization_app/tests/check_pilotage_assistant_widget.js \
  apps/customization_app/customization_app/tests/check_pilotage_assistant_links.js
```

La restriction des comptes doit aussi être vérifiée sur chaque point d’entrée
commun et historique : les trois comptes autorisés passent la garde, tandis
qu’un autre lecteur, un autre System Manager, Administrator et Guest sont
refusés avant lecture métier, accès au jeton de confirmation ou appel IA.

Les suites couvrent droits, sources et filtres, orchestration bornée, rappels,
propositions, coûts, contexte partagé, réponses tardives, liens sûrs et réouverture
des brouillons. Les tests du journal IA restent dans
`aquaworld_ia.tests.test_chat_borne`.

La recette `check_pilotage_assistant_ui_dev.py` nécessite le serveur DEV sur le
port 8000. Elle intercepte les appels IA et les confirmations, bloque les écritures
métier, contrôle les données avant/après et supprime sa session temporaire. Elle
vérifie navigation partagée et visibilité, conversation, brouillon, rappels,
liens directs frais et en cache, sélection article/conteneur, confirmations,
coûts, erreurs et affichage mobile jusqu’à 320 × 360 px.
`STOCK_ASSISTANT_UI_USER=hedi.ibidhi@gmail.com` permet la même recette avec Hedhi,
sans visiter l’analyse de marges réservée. Ajouter
`STOCK_ASSISTANT_UI_SMOKE=1` pour la recette courte : navigation et rappels,
commande native non enregistrée, retour au pilotage, inventaire déjà en cache
et widget absent de Studio.

Le widget partagé est chargé par `hooks.py` depuis
`public/js/stock_achats_assistant.js` et `public/css/stock_achats_assistant.css`.
La page Pilotage délègue au singleton ; les autres pages métier sont lues par des
adaptateurs, sans modification de leurs commandes métier.
