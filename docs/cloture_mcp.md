# Rapport du dossier mensuel au comptable

Le point d’entrée reste `customization_app.mcp_chatgpt.serveur`. Le catalogue de gestion utilise `assistant_chatgpt.OUTILS`, repris sur DEV par le catalogue combiné. Les fonctions de clôture sont réservées au protocole MCP de gestion. Aucune route REST supplémentaire. Les outils ne déclenchent aucune génération, aucun rattachement, aucune reprise SMTP et aucune lecture payante.

## Appels

1. Lire `moi()` et vérifier `cloture.site`, `environnement`, `societe_verifiee`, `acces`, `date_site`, `mois_precedent` et `version`. Le champ historique `societe` à la racine est une constante. Seul le bloc `cloture` donne le résultat de la vérification. Pour le suivi opérationnel, exiger `aquaworldservicing.opssync.pro`, `PRODUCTION`, la société vérifiée et `LECTURE_SOUS_PERMISSIONS`. Sur `mysite.localhost`, les résultats sont exclusivement DEV. Le rapport refuse les autres sites et les modes incohérents.
2. Appeler `rapport_cloture(mois)` avec le mois précédent de cette identité. Le format est AAAA-MM. Les mois clos depuis juillet 2026 sont consultables. Décembre se contrôle en janvier dans la série de décembre.
3. Appeler `detail_cloture(mois, rubrique, page=1, taille=25)`. Taille 1 à 50. Suivre `suivante` jusqu’à null. Chaque appel relit les sources autorisées. Les données peuvent évoluer entre deux pages. Refaire la synthèse si les effectifs changent. La décision sur une page concerne sa source. Utiliser la synthèse pour le rapport global.

Rubriques disponibles | Contenu
---|---
`anomalies` | Codes, références et intervalles à vérifier
`numerotation` | Trous libres et numéros réservés par d’autres mois ou des brouillons
`ventes` | Commandes, TTC, facturé et différence HT
`paiements` | Encaissements, avances, montants non affectés et liens vers les commandes
`mensuels` | Paiements et ventes mensuelles isolés avant tout diagnostic
`factures` | HT, TVA, autres taxes, montants affectés, reste
`charges` et `justificatifs` | Références, montants et comparaison de contenu avec les remises
`envois` | État du journal, présence d’un dossier, fichiers complémentaires, téléchargements
`changements` | Retards, écarts du dernier ZIP et changements des anciens mois

Les montants sont des chaînes en TND au millime. `BLOQUE` indique un refus, une source absente ou une anomalie. `A_VERIFIER` réserve la conclusion à une personne. Aucun statut ne certifie une clôture ni n’autorise un envoi. Un refus d’accès arrête les lectures avant les documents. Le rôle Assistant ChatGPT seul ne suffit pas. Le contrôle réutilise la garde comptable BRS et les droits documentaires Frappe. Les pièces ne sont jamais renvoyées. Seules les références documentaires au format prévu sont restituées.

## Contrôles et limites

- Numérotation de l’année de comptabilisation, brouillons inclus, bornée par les numéros observés et le premier numéro validé après le mois. Aucun numéro final inventé. Une réservation n’est pas une vente.
- Les commandes sélectionnées par date de livraison sont réunies avec celles des bons de livraison du mois. Rapprochement par commande, ligne, article, quantités, prix net et références individuelles de paiement. La ventilation BRS distingue TVA et taxes fixes. Les paiements en dette et les reliquats inexpliqués ne soldent aucune facture. Les anciennes avances liées ou non affectées sont distinguées du flux mensuel. Les paiements hors période, avoirs, livraisons multiples, règlements mixtes et ajustements peuvent nécessiter une revue.
- Le réglage mensuel et les groupes B2B doivent concorder. Compte Pro, Quincaillerie, Technicien et Pro Grand Rayon sont protégés, y compris les chèques et virements. Une contradiction, un lien bancaire, une avance connue ou un acompte non affecté empêche la réintégration de la vente concernée. Les données incomplètes peuvent cacher des liens. Le montant théorique est limité aux lignes ordinaires non couvertes sans règlement identifié. Il vaut la moitié des quantités valorisées au tarif Grand Rayon valable à la clôture ou, faute de tarif visible, à 60 % du prix de vente. Il ne prescrit aucune écriture.
- Les données du grand livre sont filtrées par société et permissions. Les comptes BRS servent à proposer des charges candidates. Exemptions, financements, exclusions spécifiques, retenues et justificatifs indirects restent à vérifier. Le rapport ne reproduit pas toutes les règles de la page comptable. Il n’atteste ni l’exhaustivité des écritures visibles ni le contenu fiscal des scans.
- Depuis juillet 2026, seules les entrées Envoyé avec date, identifiant de file et Message-ID servent de traces ERP. L’empreinte intégrale de l’archive et des compléments est contrôlée. Les pièces courantes sont comparées aux montants, dates, références et empreintes des fichiers réellement présents. Un dossier manuel, une simulation, une erreur ou une preuve incomplète ne suffisent pas. Une différence de visibilité peut ressembler à une suppression. Le dernier ZIP du mois est comparé séparément, même avant envoi. Une acceptation SMTP ne prouve ni lecture ni réception effective. Aucune consultation Gmail par le serveur.
- Le contrôle du dernier ZIP vérifie aussi la présence et la signature des quatre classeurs, les PDF des factures et les erreurs enregistrées par `dossier.lire_etat` pour ce même fichier. Un état expiré ou portant sur une autre version reste inconnu. Le rapport ne vérifie ni toutes les cellules des classeurs, ni la fidélité visuelle des PDF, ni la réception des relevés bancaires.
- Les règlements sur des factures d’un autre mois signalent les commandes liées sans compter ces factures dans le mois. Le reste après avance est le TTC de la commande moins les affectations explicites sur commande. Il est distinct du solde comptable des factures et de l’écart de facturation HT.
- La lecture est limitée à 40 000 lignes par extraction, 128 Mio par fichier, 640 Mio de fichiers lus par rapport. Les dépassements ou erreurs de source bloquent le rapport. Aucun résultat n’est mémorisé par le module.
- Le précontrôle isolé exige un jeu de preuves plus complet que les droits ordinaires du MCP. Les contrôles applicables sont repris localement. Aucune dépendance au répertoire de travail DEV n’est embarquée.

## Test hors site

Depuis la racine de l’application, utiliser `../../env/bin/python -B -m unittest customization_app.tests.test_cloture_lecture`. Les documents, permissions, membres du ZIP et empreintes sont fictifs. Aucun compte de production n’est substitué à l’utilisateur MCP.
