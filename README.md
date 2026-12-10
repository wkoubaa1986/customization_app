## Customize erpnext

This app allows changing some functionalities in ERPNext

### Rapprochement des pièces clients

Dans une fiche Client, Commande client ou Facture de vente, **Consulter → Rapprochement des pièces**
retrouve les liens entre les commandes, les factures, les bons de livraison et les règlements.
Le rapport explique les montants restant dus, les frais identifiés et les références qui demandent
encore une vérification. « Dont frais identifiés » est déjà compris dans le solde de dette.
Un reliquat est affecté uniquement à sa commande source encore impayée lorsqu’elle est entièrement
livrée et rapprochée TTC au millime, frais documentés comptés une seule fois. Il entre dans la dette
livrée utilisée pour le plafond, sans modifier les règlements ni répartir de montant sur une commande
soldée. La part sans BL précis reste distincte : aucune date d’échéance ni ancienneté n’est inventée.
L’écart global du compte client ne sert pas de tolérance pour effacer une différence par commande.

Les liens sont retrouvés par les identifiants déjà présents dans les pièces, avec vérification du
client, de la société, de la devise et de la validation des documents. Un montant, une date ou un
article identique ne suffit pas. Ces liens sont également utilisés par le lecteur de dettes.

Quand une facture est entièrement vérifiée et que l’utilisateur possède les droits nécessaires,
le rapport propose **Compléter les liens prouvés**. L’aperçu indique les références vides à compléter.
L’application complète les références de commande ou de livraison dont la référence de ligne
est déjà présente. Les lignes retrouvées seulement par transitivité restent des preuves de lecture.
Après confirmation, seuls ces liens et leurs indicateurs de facturation sont actualisés ; les montants, les lignes de référence des
règlements et les écritures comptables restent inchangés. Le plan est revérifié au moment de
l’application et chaque facture conserve une trace des champs complétés et de leurs preuves.
Un changement intervenu depuis l’aperçu impose d’actualiser le rapport.

#### License

mit
