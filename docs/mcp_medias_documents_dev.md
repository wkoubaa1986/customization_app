# MCP DEV : photos multiples et Documents produit IA

Version du catalogue combiné lors de la recette de novembre : **0.8.1, 80 outils**, dont 12 ajoutés le 17 novembre.
Développement et recette du 17 novembre 2026 sur `mysite.localhost` uniquement.
Ces chiffres sont historiques. Le parcours du 26 décembre concerne Articles avec sessions et le combiné DEV.

## Fiches, manuels et traductions sans session ni IA du site

Une fois le [circuit direct](sessions_articles.md) activé, omettre `session`. Seuls les articles publiés sont éligibles.
Les consignes écrites par l’entreprise restent en lecture pour le rédacteur. Une photo d’article se modifie toujours
dans une copie avec revue humaine. Le choix des illustrations de la fiche se fait dans le dossier.

1. Lire `dossier_redaction(code)` et les variantes par pages. Voir images et pages sources avec `voir_media_fiche`.
   Pour un exemple validé, appeler `documents_produit(validees=1)` puis `lire_document_produit(document, exemple=1)`.
2. Choisir ou créer un [format](#formats-de-fiche), puis l’appliquer au dossier.
3. Rédiger selon le schéma reçu. Comparer les modèles avec `apercu_fiche(code, contenu)` et vérifier chaque source.
   Corriger les constats et les points. Relire le résultat de `enregistrer_fiches` avant `appliquer=1`.
   Pour une correction, fournir le nom de la version relue dans `precedente`.
4. Lire toutes les pages de `apercu_fiche(document, modele="actuel")`. Pour paginer, utiliser
   `empreinte_attendue=empreinte_lot`. Pour valider, envoyer `valider_fiches(document, empreinte)` avec
   l’empreinte de la composition actuelle. La validation est immédiate et concerne uniquement la dernière version
   de la langue concernée. Toute modification des données ou des images impose une nouvelle vérification.
5. Valider la mère avant les variantes. Envoyer les variantes par lots de 1 à 50, avec le code parent et les
   `specificites` ou le `contenu` de chacune. Suivre `suivre_documents_produit(dossiers=[dossier], gamme=1)`.
   Reprendre les échecs par code. Si seul le statut de la mère a changé ou si un PDF manque, envoyer
   `{"code":"VARIANTE","reprendre":1}` dans `variantes`. Pour un lot de fiches françaises, suivre le parcours ci-dessous.
   La validation joint le PDF privé à la variante et laisse un commentaire daté avec le compte et l’empreinte.

Aucune de ces étapes ne demande de budget IA. Seule une demande expresse pour l’IA du site autorise
`ia_du_site=1` dans `generer_fiches_techniques` ou dans `lancer_document_produit` pour les actions payantes.
Le circuit direct ne donne pas accès à la validation native de l’écran par `lancer_document_produit`.

### Traiter les fiches françaises d’une gamme

Articles avec sessions **2.5.0** et combiné DEV **1.5.0**, circuit direct activé sur la source et le
coordinateur. Les outils de lot n’acceptent ni `session` ni `ia_du_site`. Le serveur vérifie les droits du
compte sur le dossier, les versions et les articles concernés. Les exemples ci-dessous abrègent le champ
`resultat` de la réponse MCP. Les noms de version, de lot et les empreintes sont illustratifs.

**Parcours pour une demande complète**

1. Lire `dossier_redaction(code="AP-M")` et les pages suivantes, puis `diagnostiquer_fiche(code="AP-M")`.
   Inspecter les photos et sources avec `voir_media_fiche`. Vérifier les sigles, leur objet et leur portée.
2. Simuler puis appliquer `actualiser_fiche` pour la présentation. Pour une modification technique, rédiger
   les lignes touchées et appeler `enregistrer_fiches` avec la version précédente et le contenu complet.
   Relire le diagnostic. Grouper toutes les questions de confirmation en une demande à la personne.
   Après sa réponse seulement, simuler puis appliquer `confirmer_fiche` avec ses paroles exactes.
3. Relire `apercu_fiche(document="M2", modele="actuel")` en entier puis appeler
   `valider_fiches(document="M2", empreinte=empreinte)` pour la mère si sa validation est demandée.
   Toute actualisation qui crée une version, même graphique, crée un brouillon. Les variantes conservent
   leur rattachement à la précédente mère validée jusqu’à la prochaine synchronisation.
   Si une variante répond `mere_non_validee` pour une mère plus récente, ne corrigez pas ses lignes.
   Suivez `suite` vers `diagnostiquer_fiche(document="M2")`, résolvez les blocages de la mère, validez-la
   puis synchronisez. La synchronisation, la validation de la gamme et le suivi signalent par exemple
   `{"mere_en_attente":{"document":"M2","numero":2,"bloquants":1,"resume":{"conformite_absente":1}},"suivant":"diagnostiquer_fiche"}`.
   Même avec `appliquer=1`, aucune variante rattachée à l’ancienne mère n’est alors traitée.
   Le suivi d’un ancien lot conserve les totaux de l’époque et dirige la suite vers le nouveau brouillon.
4. Appeler `synchroniser_variantes` en simulation puis en écriture. Contrôler les lignes gardées et les écarts.
   Rédiger avec `enregistrer_fiches` uniquement les variantes absentes ou à réécrire, par groupes de 50 au plus.
   Une variante précédemment validée peut maintenant avoir un nouveau brouillon.
5. Pour valider les variantes sélectionnées, appeler `valider_fiches_lot(code="AP-M", toutes=1, appliquer=0)`,
   puis `suivre_lot_fiches(lot=lot)` jusqu’à la fin de la simulation. Lire les refus et les avertissements.
   Reprendre les arguments de `suite` avec `appliquer=1` et le `jeton_lot` rendu. Suivre ce nouveau lot.
6. La validation produit déjà les PDF. Pour les recomposer seuls si nécessaire, utiliser `regenerer_pdf_lot`
   et `suivre_lot_fiches`. Rapporter les validations, les versions déjà validées, les refus et leur raison,
   les avertissements, les pages et les liens privés. Utiliser `telecharger_document_produit` pour les fichiers.

**Paramètres et réponses**

- `actualiser_fiche(code="AP-M", domaines=["photos","legendes","presentation"], appliquer=0)`
  accepte aussi `document` à la place du code, `mise_en_page` pour la présentation et `donnees` pour le diagnostic.
  Domaine omis ou liste vide pour tout examiner. Par exemple
  `{"document":"M1","domaines_repris":["photos"],"lignes_touchees":[],"suite":{"outil":"actualiser_fiche","arguments":{"document":"M1","domaines":["photos","legendes","mise_en_page"],"appliquer":1}}}`.
  Relire la dernière mère en cas de version périmée. Les données, sources ou sélections modifiées restent
  dans `domaines_restants` jusqu’à une reprise par le rédacteur.
- `synchroniser_variantes(code="AP-M", variantes=[], appliquer=0)` prend toutes les variantes cochées.
  `variantes` peut aussi désigner une liste de codes distincts. Restreindre `domaines` si nécessaire à
  `rattachement`, `commune`, `specificites`, `photos`, `legendes`, `presentation` ou `mise_en_page`.
  Exemple de réponse après application
  `{"lot":"L1","classes":{"commune":44,"specificites":1},"a_rediger":["V1"],"suivant":"dossier_redaction"}`.
  Les autres classes sont `a_jour`, `rattachement`, `presentation` et `echec`. Lire les corrections
  `gardees`, les `contradictions` et `a_revoir` par variante. Une mère validée est indispensable. Les variantes
  absentes ou hors sélection sont signalées individuellement. Au-delà de 50 variantes en écriture, suivre le lot.
- `valider_fiches_lot(code="AP-M", variantes=["V1","V2"], appliquer=0)` renvoie par exemple
  `{"lot":"L2","etat":"En attente","total":2,"suite":{"outil":"suivre_lot_fiches","arguments":{"lot":"L2"}}}`.
  Remplacer `variantes` par `toutes=1` pour les dernières variantes cochées, ou fournir uniquement
  `documents=["M2","F1","F2"]` comme sélection pour inclure une mère, traitée en premier.
  Le rapport de simulation contient par version `admissible`, `empreinte`, `pages`, `resume`, et en cas de refus
  `raison` et `issue`. En application, le serveur exige la même sélection et le `jeton_lot` de la simulation
  terminée du compte. Ni `empreinte_lot` de pagination ni l’empreinte d’un document ne conviennent.
  Une version remplacée, une image modifiée, une preuve manquante ou un point ouvert bloque seulement la fiche
  concernée. Une variante attachée à un brouillon exige une reprise après validation de la mère.
- `regenerer_pdf_lot(code="AP-M", toutes=1, appliquer=0)` inclut la dernière mère et les dernières variantes.
  Pour les seules variantes, fournir `code` et `variantes`. Pour des versions précises, même anciennes,
  fournir `documents` seuls comme sélection. Exemple après `appliquer=1` et suivi
  `{"lot":"L4","totaux":{"régénéré":1,"inchangé":44},"suivant":"suivre_documents_produit"}`.
  Le moteur actuel utilise le contenu et le contexte archivés. Le statut est conservé. Un rendu identique
  (pages, texte et liens) garde le PDF existant. Une image illisible ou une erreur de composition figure
  dans les refus. Corriger la cause et relancer.
- `suivre_lot_fiches(lot="L3")` ou `suivre_lot_fiches(code="AP-M")` pour le dernier lot du compte.
  Exemple de rapport final
  `{"etat":"Terminé","progression":100,"traites":2,"total":2,"totaux":{"validé":1,"refusé":1},"documents":[{"document":"F1","statut":"validé","pages":5,"pdf":"/private/files/F1.pdf"},{"document":"F2","statut":"refusé","resume":{"contradiction_mere":1}}],"suite":{"outil":"diagnostiquer_fiche","arguments":{"document":"F2"}}}`.
  Un lot inconnu ou appartenant à un autre compte reste inaccessible. Un traitement interrompu donne
  l’appel de reprise. Après un autre lancement, utiliser l’identifiant du lot pour retrouver son rapport.

Les réponses donnent `suivant` et l’appel `suite` avec ses arguments. Lire `resume`, `bloquants`,
`avertissements` et `pret_a_valider` une fois le traitement terminé. Les sélections explicites sont limitées
à 250 entrées distinctes dans un seul dossier. Les simulations ne changent aucune version, pièce jointe
ou validation. Les compositions longues, même simulées, enregistrent le suivi technique et le rapport privé.
Un seul traitement occupe le dossier. Un rejeu réutilise les validations réussies et retente les échecs
d’exécution. Après correction d’une version refusée par le diagnostic, refaire la simulation.

### Reprendre les fiches après modification du dossier

Dans `dossier_redaction`, `documents_produit` et `suivre_documents_produit`, lire `domaines_modifies` et
`actualisation` pour les fiches françaises. Une modification de mise en page ou de photos seule permet de
conserver le texte. Pour les données techniques, sources ou variantes cochées, vérifier `lignes_touchees` et
`nombres_gamme`. La lecture individuelle expose les cinq `empreintes_domaines`, y compris sur les anciennes
versions. L’empreinte de l’aperçu reste obligatoire pour valider.

Avec `gamme=1`, distinguer la reprise de la partie commune, les spécificités, les photos, la mise en page
et le rattachement. Un nouveau numéro de mère seul n’impose aucune rédaction. Après validation de la mère,
simuler `enregistrer_fiches(code="MODELE", variantes=[{"code":"VAR","reprendre":1}], appliquer=0)` sur les
brouillons de l’agent. Relancer avec `appliquer=1` après relecture. Le serveur compare les lignes à la mère
d’origine et conserve les ajouts, adaptations et retraits. Si le serveur indique que les spécificités ont
changé ou que la mère d’origine est inaccessible, relire la fiche, ses corrections et les données de l’article
avant de préparer une nouvelle version. La variante modèle reste protégée.

Une ligne reprise à l’identique conserve les justifications et les confirmations applicables. Pour
`contradiction_mere`, lire la ligne d’origine avec l’issue `ligne_mere`, puis citer les données de la variante,
obtenir une confirmation pour cette seule référence ou remettre le texte et la source de la mère.
Dans les adaptations d’une variante, **Fiche du produit** et les anciens numéros des fiches mères du
même dossier renvoient à la mère validée de rattachement. La synchronisation remplace ces numéros par le
libellé stable. La même rubrique garde ses mesures communes. Justifiez chaque nombre ajouté pour la variante.
Une mention de conformité ne change ni d’objet ni de portée. **Connaissances générales** entraîne un
avertissement `connaissances_generales` à relire et ne justifie aucun nombre ni sigle.

Contrôler la nouvelle version avec `diagnostiquer_fiche` et relire le PDF avant validation.

### Diagnostic d’une version enregistrée

Les catalogues Articles avec sessions 2.5.0 et combiné DEV 1.5.0 proposent `diagnostiquer_fiche` en lecture seule.
Donner `document` pour une version précise ou `code` pour le dernier français de l’article, du modèle ou de la
variante. Avec `type_document="Manuel d'utilisation"`, le code désigne le manuel de gamme. Le contrôle utilise
les droits du compte et les mêmes règles que l’écran. Il n’enregistre aucune version et n’appelle aucune IA.

Lire `points_a_verifier`, `resume` par code, `bloquants`, `avertissements`, `nombre_leves` et `pret_a_valider`.
Les listes `constats` puis `leves` partagent une pagination de 100 constats au plus. Les compteurs restent globaux.
Reprendre `debut_suivant` dans `debut` avec `empreinte_attendue=empreinte_diagnostic` jusqu’à la fin.
Si le diagnostic change, recommencer. Cette empreinte ne sert pas à valider une fiche.

Chaque constat donne l’`endroit` technique, le `libelle_endroit` lisible, la `valeur`, la `source_citee`,
la `gravite`, la `cause`, la `raison` et la `solution`. Une levée donne aussi la `source` et la `justification`.
Les constats ouverts donnent dans `issues` les appels possibles dans l’ordre, avec `outil`, `arguments` et
les éventuels champs `a_completer`. Utiliser `issues_points` pour les points saisis. Choisir la démarche
adaptée, relire la version complète pour toute correction et conserver ses justifications applicables.
Une proposition `confirmer_fiche` fournit la `question` à poser. Ajouter les champs demandés dans l’entrée
de `confirmations`, après réponse uniquement. Ne pas exécuter toutes les propositions à la suite.
Les brouillons restent enregistrables. En cas de blocage, `message_controles` ou l’erreur de validation
résume les nombres par code et renvoie à `diagnostiquer_fiche`. Corriger les points et les blocages,
signaler les avertissements, puis vérifier l’aperçu final comme à l’étape 4.
Pour les décomptes de gamme et les bornes calculées des attributs, citer `Calcul ERPNext` sur la ligne.
Les identifiants connus du dossier sont écartés des valeurs et des preuves. Les chiffres des autres termes
restent contrôlés, y compris dans `IP65`. Une preuve portant `AC220V` peut justifier « 220 V ».
Sur le circuit direct uniquement, présenter chaque ligne et sa valeur à la personne. Ne jamais confirmer
de sa propre initiative ou pour passer un contrôle. Un accord général vaut pour les seules lignes montrées.
Après réponse explicite, appeler `confirmer_fiche(document, confirmations, appliquer=0)` sur le dernier
brouillon français. Reprendre `endroit`, `code` et `valeur` du constat, ajouter `paroles` avec la citation exacte.
La simulation donne la question, le texte et la portée. Vérifier les lignes puis envoyer le même lot avec
`appliquer=1`. Une version est créée pour le lot. Un nouvel essai identique indique `deja_confirme`.
Suivre `diagnostic` et `suite` sur le document retourné. Les rubriques du manuel sont admises avec son
`type_document`, les autres champs du manuel et les traductions sont exclus. Le commentaire de validation
dénombre les lignes par origine et conserve les avertissements. Le journal nominatif reste à l’écran.

Pour `conformite_absente`, une entrée par sigle, même dans une seule rubrique. Utiliser
`genre="conformité"`, `sigle=valeur` et la réponse de la personne pour choisir `objet` parmi
`Produit complet`, `Composant` et `Définition du sigle`. Pour un composant, renseigner aussi `composant`
avec son nom figurant dans le texte. Une définition couvre uniquement la ligne explicitement confirmée.
Une déclaration sur la mère couvre la même ligne héritée avec sa référence, dans sa portée et à texte inchangé.
Une déclaration sur une variante ne se transmet pas. Ni photo, ni consigne, ni information ordinaire, ni
reprise historique ne prouve une conformité. Aucune déclaration n’ajoute de signe au PDF.

Pour la recette DEV après migration d’`aquaworld_ia`, vérifier les mêmes sous-totaux dans le bandeau, dans
la fiche et par `diagnostiquer_fiche`. Rejouer le patch `confirmations_fiches` sans nouvelles lignes.
Vérifier sur une correction en brouillon que changer la valeur produit `confirmation_perimee`.
En cas de retour au code précédent, retirer d’abord le nouveau catalogue MCP, puis restaurer la version
compatible de l’application. Conserver le journal des confirmations et les versions pour la reprise.

### Manuel de gamme

Utiliser les mêmes outils avec `type_document="Manuel d'utilisation"`. Le défaut reste `Fiche technique`.
Ce choix vise Document Produit. Manuel Article garde son circuit distinct.

- Lire le dossier sur le code parent. Chercher des exemples avec `documents_produit(validees=1)` puis
  `lire_document_produit(exemple=1)`, avec le type du manuel aux deux appels.
- Choisir une version active dans `formats_fiche` ou en créer une avec `enregistrer_format_fiche`.
  Donner à `preparer_dossier_produit` le type et `valeurs={"format_manuel":"Manuel d'utilisation · v1"}`
  si cet identifiant est encore actif. Le format règle le plan et la présentation du manuel uniquement.
  Le modèle 1 page et les lots de variantes restent réservés aux fiches.
- Donner le code parent à `enregistrer_fiches`. Dans une rubrique, indiquer le modèle concerné dans `article`.
  Utiliser `image="I1"` pour une photo du dossier ou `image="S1 p.1"` pour une page sélectionnée.
  La légende, la position et la largeur suivent le schéma rendu par `dossier_redaction`.
- Citer dans `source` les références exactes du dossier. Les instructions sensibles doivent se retrouver
  dans les sources citées. Une image sans texte ne justifie aucune instruction. Sans page fournisseur
  lisible, demander une consigne écrite de l’entreprise dans le dossier, la reprendre et citer `Consignes`.
  Le serveur refait les contrôles à la validation. Le sens des instructions reste à vérifier.
- Lire `apercu_fiche` puis `valider_fiches` avec le type manuel, le nom de version et l’empreinte individuelle.

### Traduction par le client

Lire le dernier français validé de la fiche, de la variante ou du manuel avec `lire_document_produit`.
Transmettre à `apercu_fiche` puis à `enregistrer_fiches` le code parent, le type, `source_fr`, `langue`
et le `contenu` complet traduit. Conserver la structure, les lignes, les sources, les références, les unités,
les nombres et les avertissements français, y compris le texte des rubriques de sécurité.
La langue fixe le sens de lecture et les polices. Pour corriger, fournir aussi `precedente` dans cette langue.
Relire et valider la version enregistrée avec sa propre empreinte. La traduction ne remplace jamais le PDF
français joint à la variante. L’action native `traduire` appelle l’IA du site et demande un accord explicite.

### Recette HTTP locale du manuel et des traductions

Sur le DEV jetable, après les synchronisations des n° 135, 136 et 138, vérifier le format initial du manuel,
les droits et les prérequis locaux décrits ci-dessous. Choisir un autre modèle synthétique publié réservé
à cet essai. Préparer son dossier dans le studio, sans version ni plan ou format de fiche, avec au moins
une variante cochée. Ajouter une petite photo commune en première illustration et un PDF synthétique commun
en première source. Sélectionner la page 1. Son texte doit contenir ces deux lignes exactes.

```text
Test local de 5 L.
Attention au test.
```

Depuis `frappe-bench/sites`, remplacer MODELE par son code et exécuter hors autre activité IA.

```sh
../env/bin/python -B ../apps/customization_app/customization_app/tests/check_manuel_mcp_dev.py MODELE
```

La commande vérifie l’application du format, le refus d’une étape sans preuve, les deux illustrations,
la correction, la recherche d’un exemple, les traductions anglaises du manuel et de la fiche, les refus
d’altération, les aperçus et les PDF privés par le MCP Articles local. Le compteur global du Journal IA
doit rester identique. Un brouillon refusé et quatre versions validées restent en DEV pour relecture.

### Recette HTTP locale des fiches et variantes

Sur le DEV jetable, synchroniser les schémas des travaux 135 et 136, charger les formats de départ et vérifier
les droits du **compte Articles** sur la source (dont lecture et création de Format Fiche). Le compte du combiné
DEV est distinct. Utiliser le site local `mysite.localhost` comme coordinateur et source dans le même bench,
avec le provisionnement des sessions opérationnel, le serveur local sur le port 8000, les workers et XeLaTeX.
Prévoir un modèle de test publié, sans dossier, avec deux variantes actives et sans synchronisation externe.
Le compte doit être libre d’autres sessions. Effectuer l’essai hors autres travaux IA pour comparer le Journal IA.

Depuis `frappe-bench/sites`, remplacer MODELE par son code.

```sh
../env/bin/python -B ../apps/customization_app/customization_app/tests/check_fiches_directes_dev.py MODELE
```

Le script passe par le MCP Articles HTTP local pour chaque opération métier. Il vérifie le refus d’une génération
sans accord, l’ordre, l’empreinte, la reprise partielle, les paquets concurrents, les PDF et une modification
de l’article dans une copie ouverte. Il abandonne uniquement cette copie de test et conserve les fiches et PDF
pour relecture. Le compteur du Journal IA doit rester identique. Pour rejouer, utiliser un autre modèle vierge.
Pour une copie existante ayant déjà modifié le dossier du même modèle, ajouter
`--ancienne-session IDENTIFIANT` à la commande. Ce mode contrôle uniquement le refus en indiquant
la session concernée et laisse la copie ouverte. La publication et son annulation restent à vérifier
séparément avec un validateur humain.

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
En génération payante sur demande expresse uniquement, pour conserver une mère corrigée et actualiser les variantes déjà couvertes, utiliser
`lancer_document_produit(action="variantes")`. Ne choisir `forcer=1` dans le lot complet qu’après accord explicite.

La signature historique antérieure à `format_fiche` reste admise pour ce seul écart. Vérifier tout autre écart de schéma avant migration.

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

## Outils historiques de Documents produit IA hors circuit direct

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
{"codes":["CODE-PRODUIT","CODE-VARIANTE"],"generer_pdf":1,"appliquer":0,"ia_du_site":1}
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
L’écriture des formats par le connecteur exige le circuit direct des fiches.
Ne jamais classer une écriture comme lecture pour la faire passer dans le connecteur.
