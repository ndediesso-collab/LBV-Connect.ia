# ORIA Commerce C3 — Billetterie MVP

## Décision de périmètre

C3 fournit un moteur unique de billetterie pour les entreprises ORIA, avec ou sans assistant IA.

- Les ventes manuelles du tableau de bord et les commandes publiques créent les mêmes commandes et utilisent le même stock.
- Un futur assistant ne doit pas créer un deuxième système : il appelle le même moteur de commande avec la source `assistant`.
- Les moyens de paiement du MVP sont limités à Airtel Money et Moov Money, avec vérification manuelle par l'organisateur.
- WhatsApp Cloud API et les paiements marchands automatisés sont hors périmètre de cette livraison.
- Le lien WhatsApp prérempli est une aide d'envoi manuel ; ORIA ne prétend pas envoyer le message automatiquement.

## Flux acheteur

1. L'organisateur crée un événement en brouillon et ses catégories (ex. Standard, VIP).
2. Il renseigne le lieu, les dates, le stock, le numéro Airtel Money, le numéro Moov Money et les consignes.
3. Il publie l'événement et partage son URL publique `/e/{slug}`.
4. L'acheteur choisit une catégorie et une quantité (1 à 8), puis renseigne son nom et son numéro E.164.
5. ORIA crée une commande `pending_payment`, réserve temporairement le stock et crée/relie une fiche CRM via l'identité `web`. Les identités WhatsApp et web ne sont jamais fusionnées automatiquement.
6. L'acheteur effectue le transfert dans l'application Airtel Money ou Moov Money, puis soumet sa référence de transaction.
7. L'organisateur vérifie l'encaissement dans son canal marchand et clique sur « Valider le paiement ».
8. La validation émet un QR code différent pour chaque billet acheté. Une commande de 3 places produit 3 billets.
9. L'acheteur télécharge son PDF et peut ouvrir WhatsApp avec un message de confirmation prérempli.
10. À l'entrée, un membre autorisé scanne le QR depuis l'écran de contrôle. Le premier passage est accepté ; les suivants sont refusés comme déjà utilisés.

## Flux sans assistant et avec assistant

### Sans assistant
- L'entreprise publie l'événement et partage le lien.
- Les acheteurs passent commande sans compte ORIA.
- L'équipe vérifie les références Airtel/Moov, valide la commande et transmet le PDF ou le lien au client.
- Les ventes en espèces peuvent être enregistrées depuis le tableau de bord et sont confirmées immédiatement.

### Avec assistant
- L'assistant présente l'événement et répond aux questions.
- Il peut préparer une commande et collecter les mêmes informations.
- La commande est créée dans ce même moteur, avec `source = assistant`.
- L'assistant ne peut jamais déclarer un paiement reçu sur la seule affirmation du client. La confirmation passe par le même contrôle marchand que pour les ventes manuelles, tant que l'API de paiement n'est pas intégrée.

## Statuts

- Commande : `pending_payment`, `payment_submitted`, `paid`, `rejected`, `cancelled`, `refunded`, `expired`.
- Billet : `valid`, `checked_in`, `cancelled`, `refunded`.
- Événement : `draft`, `published`, `cancelled`, `completed`.

Les commandes publiques réservent leur stock 30 minutes. Après soumission d'une référence de paiement, la réservation est prolongée à 24 heures. Les commandes manuelles gardent une réservation de 24 heures tant que le paiement n'est pas confirmé.

## Routes API

### Organisateur (Bearer Supabase requis)
- `GET /commerce/businesses/{business_id}/events`
- `POST /commerce/businesses/{business_id}/events`
- `PATCH /commerce/events/{event_id}` (événement en brouillon uniquement)
- `POST /commerce/events/{event_id}/status`
- `GET /commerce/events/{event_id}/ticket-types`
- `POST /commerce/events/{event_id}/ticket-types`
- `GET /commerce/events/{event_id}/orders`
- `POST /commerce/events/{event_id}/orders/manual`
- `POST /commerce/events/{event_id}/orders/{order_id}/validate-payment`
- `POST /commerce/events/{event_id}/check-in`

### Acheteur public
- `GET /public/commerce/events/{slug}`
- `POST /public/commerce/events/{slug}/orders`
- `POST /public/commerce/orders/payment-submission`
- `GET /public/commerce/orders/{access_token}`
- `GET /public/commerce/orders/{access_token}/tickets.pdf`

## Sécurité

- Tables C3 avec RLS activé et accès direct révoqué, y compris pour `service_role`.
- RPC `SECURITY DEFINER`, `search_path = pg_catalog, public`, exécutables uniquement par `service_role`.
- Le backend vérifie le Bearer Supabase pour toutes les opérations organisateur.
- Les liens publics de commande utilisent un secret aléatoire de 256 bits ; seul son SHA-256 est stocké.
- Les QR sont des UUID aléatoires et ne donnent aucun droit de lecture CRM.
- Le check-in vérifie l'entreprise, l'événement, le rôle de l'utilisateur et le statut du billet sous verrou transactionnel.
- Les événements et paiements sont indépendants des packs IA : la billetterie de base ne requiert pas d'assistant.
- L'acheteur n'est pas autorisé à marquer sa commande comme payée. Seul un membre habilité peut confirmer après vérification réelle.

## Installation

Sur la base Supabase existante où C1 et C2 sont déjà installés, exécuter uniquement :

1. `Backend/oria_commerce_c3_ticketing.sql`

Ne pas rejouer C1 ou C2. La CI applique C1, son correctif, C2 puis C3 sur une base PostgreSQL jetable.

## Critères de livraison de l'événement

- Créer et publier un événement réel de test.
- Définir au moins deux catégories de billets et des quantités limitées.
- Acheter avec Airtel Money puis soumettre une référence.
- Acheter avec Moov Money puis soumettre une référence.
- Vérifier manuellement chaque encaissement avant émission.
- Télécharger et ouvrir les PDF ; chaque billet possède un QR distinct et un nom de fichier basé sur le numéro WhatsApp et une abréviation du prénom.
- Vérifier le refus d'une commande dépassant le stock.
- Tester un QR valide, un QR déjà utilisé et un QR d'un autre événement.
- Enregistrer une vente espèces depuis le tableau de bord.
- Rejouer le parcours avec un compte opérateur et confirmer qu'un lecteur ne peut pas valider les paiements ou effectuer des check-in.
