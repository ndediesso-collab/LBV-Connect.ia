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


## WhatsApp Cloud API — C3.1

### Fonctionnement livré dans cette branche

- Le webhook Meta est exposé sur `GET/POST /webhooks/whatsapp`.
- La requête GET répond au challenge Meta uniquement si `hub.verify_token` correspond à la variable serveur.
- Chaque POST est vérifié avec `X-Hub-Signature-256` et le secret de l'application Meta avant traitement.
- Les messages entrants sont rattachés à l'assistant public configuré par `ORIA_WHATSAPP_ASSISTANT_SLUG`.
- Les numéros gabonais saisis au format local (ex. `077…`) sont convertis vers l'indicatif international configuré par `ORIA_WHATSAPP_DEFAULT_COUNTRY_CODE` (par défaut `241`).
- La session WhatsApp réutilise le moteur Assistant ORIA existant, son historique, sa facturation en crédits Pro/Business et son système actuel de confirmation des demandes et de notifications propriétaire.
- Le numéro WhatsApp fourni par le webhook Meta est traité comme identité de contact vérifiée pour la collecte ; il n'est pas demandé une seconde fois au client.
- Les commandes textuelles `CONFIRMER` et `ANNULER` permettent de confirmer ou d'annuler un brouillon de demande lorsque l'assistant en a préparé un.
- Après une validation manuelle de paiement dans C3, le backend prépare le PDF avec les QR codes et tente de l'envoyer au numéro WhatsApp du client via Cloud API.
- Les ventes en espèces validées immédiatement suivent également le chemin de livraison.
- Si l'envoi automatique échoue, la validation du paiement reste acquise et le tableau de bord conserve le lien WhatsApp manuel de secours. Une route authentifiée permet de relancer explicitement la livraison : `POST /commerce/events/{event_id}/orders/{order_id}/deliver-ticket`.
- Une validation répétée d'une commande déjà payée ne relance pas automatiquement un second envoi.

### Configuration Render

Ajouter les variables suivantes au service backend Render (ne jamais les enregistrer dans GitHub ou dans le frontend) :

| Variable | Rôle |
| --- | --- |
| `ORIA_WHATSAPP_ACCESS_TOKEN` | Jeton d'accès permanent / système Meta autorisé à envoyer les messages |
| `ORIA_WHATSAPP_PHONE_NUMBER_ID` | ID du numéro WhatsApp Business Platform |
| `ORIA_WHATSAPP_APP_SECRET` | Secret de l'application Meta, utilisé pour vérifier les signatures POST |
| `ORIA_WHATSAPP_WEBHOOK_VERIFY_TOKEN` | Secret aléatoire créé par ORIA et saisi aussi dans la configuration Meta du webhook |
| `ORIA_WHATSAPP_SESSION_SECRET` | Secret aléatoire long utilisé pour dériver les sessions WhatsApp visiteur |
| `ORIA_WHATSAPP_ASSISTANT_SLUG` | Slug de l'assistant public auquel ce numéro est relié |
| `ORIA_WHATSAPP_GRAPH_API_VERSION` | Version Graph API ; valeur par défaut actuelle : `v27.0` |
| `ORIA_WHATSAPP_DEFAULT_COUNTRY_CODE` | Indicatif pays par défaut pour les numéros locaux ; `241` pour le Gabon |
| `ORIA_WHATSAPP_TICKET_TEMPLATE_NAME` | Nom facultatif d'un modèle Utility approuvé avec en-tête DOCUMENT et trois variables de corps |
| `ORIA_WHATSAPP_TICKET_TEMPLATE_LANGUAGE` | Code de langue exact du modèle approuvé ; valeur par défaut : `fr` |

Pour After School Party, l'assistant actuellement publié dans l'environnement ORIA utilise le slug `after-school-party-1c5d1cac9c294fa9`. Vérifier qu'il s'agit toujours du slug actif avant de le mettre dans Render.

### Configuration du webhook Meta

- URL de rappel : `https://lbv-connect-api.onrender.com/webhooks/whatsapp` (adapter si le service Render utilise un autre domaine public).
- Verify token : même valeur que `ORIA_WHATSAPP_WEBHOOK_VERIFY_TOKEN`.
- S'abonner au champ WhatsApp `messages`.
- Renseigner le `App Secret` Meta dans Render et utiliser un jeton système durable avec la permission d'envoyer les messages WhatsApp.
- Vérifier le numéro de téléphone Cloud API et le `phone_number_id` dans WhatsApp Manager / Meta App Dashboard.

### Modèle de billet pour livraison proactive

Un client qui a uniquement saisi un numéro WhatsApp dans un formulaire web n'a pas nécessairement ouvert une fenêtre de service WhatsApp. Pour une livraison proactive fiable, créer et faire approuver dans WhatsApp Manager un modèle Utility avec :

- En-tête : Document.
- Corps : `Bonjour {{1}}, votre paiement pour {{2}} est confirmé. Votre billet électronique (commande {{3}}) est joint à ce message.`
- Exemples : nom du client, nom de l'événement, référence de commande.
- Nom recommandé : `oria_ticket_delivery`.

Configurer ensuite `ORIA_WHATSAPP_TICKET_TEMPLATE_NAME=oria_ticket_delivery` et le code de langue exactement approuvé. Sans ce modèle, le code tente un envoi document de session client ; Meta peut le refuser si le client n'a pas récemment écrit à ce numéro. Le fallback manuel est conservé.

### Limites de cette première connexion

- Cette version relie un seul `phone_number_id` à un seul assistant public via les variables Render ci-dessus (premier raccordement After School Party).
- L'onboarding libre-service de plusieurs entreprises, chacune connectant son propre numéro WhatsApp, nécessitera l'intégration Meta Embedded Signup / Tech Provider et une table de correspondance multi-tenant ; ce n'est pas activé dans ce premier lot.
- Le premier webhook traite les messages texte et les réponses interactives simples. Les médias, notes vocales et pièces jointes entrantes ne sont pas encore interprétés par l'assistant.
- Le parcours conversationnel WhatsApp utilise le système générique de demandes de l'assistant déjà existant. Le raccordement d'un brouillon IA à une commande C3 structurée (type de billet, quantité, événement) doit être fait explicitement avant de considérer qu'une conversation crée directement une commande de billetterie.
- L'API WhatsApp réelle ne sera active qu'après configuration des variables Render, validation du webhook côté Meta et abonnement au champ `messages`.

### Tests

- `Backend/tests/test_oria_whatsapp_cloud.py` teste la vérification HMAC, la normalisation du numéro, l'envoi Graph API simulé et la vérification du challenge webhook.
- Le workflow CI compile les nouveaux modules Assistant / WhatsApp et exécute ces tests hors ligne.


## Portefeuille organisateur et commission — C21

C21 ajoute une comptabilité propre à la billetterie, en réutilisant les commandes, événements et billets C3 existants.

- Chaque commande qui passe en état `paid` est ventilée une seule fois, au niveau base de données : montant brut encaissé, commission plateforme de 250 XAF par billet payé, puis montant net attribué à l'organisateur.
- Une commande gratuite n'entraîne aucune commission. Les billets payants doivent avoir un prix unitaire suffisant pour couvrir la commission.
- Les écritures sont append-only et protégées par une clé d'idempotence unique par vente, remboursement ou réservation de reversement.
- Un remboursement génère les écritures inverses de l'affectation initiale. Les frais de prestataire restent séparés de la commission plateforme.
- Chaque organisation ne peut consulter que son propre portefeuille. L'accès est réservé aux propriétaires et administrateurs de l'organisation.
- Les événements classiques d'Oria qui partagent C3 restent exclus du portefeuille marketplace. Seuls les événements créés par le frontend autonome et explicitement inscrits dans `oria_commerce_ticketing_marketplace_events` sont soumis à cette commission.
- La demande de reversement réserve le solde disponible sous verrou transactionnel, ce qui bloque les demandes concurrentes qui dépasseraient le montant disponible. Une annulation est possible tant que la demande est en attente de vérification et libère la réservation.
- Les états `processing` et `ambiguous` gardent le montant réservé. Un échec définitif libère la réserve ; un reversement confirmé exige une référence prestataire et inscrit le mouvement de sortie en clearing.
- La création d'un événement marketplace passe par `oria_commerce_ticketing_marketplace_event_create_v1`, qui crée l'événement C3 et l'inscrit dans le périmètre marketplace dans une seule transaction. Les événements Oria existants ne sont pas soumis à la commission.
- La vue globale `oria_commerce_ticketing_admin_overview_v1` et les transitions `oria_commerce_ticketing_payout_admin_update_v1` sont accessibles uniquement via le backend et l'allowlist serveur `TICKETING_PLATFORM_ADMIN_USER_IDS`.

### RPC et routes ajoutées

- `GET /commerce/businesses/{business_id}/wallet`
- `POST /commerce/businesses/{business_id}/payout-requests`
- `POST /commerce/payout-requests/{payout_request_id}/cancel`
- `GET /commerce/marketplace/admin/finance`
- `POST /commerce/marketplace/admin/payout-requests/{payout_request_id}/status`

La migration `Backend/oria_commerce_ticketing_wallet_c21.sql` doit être exécutée après C20. Elle n'est pas lancée automatiquement au démarrage du backend. Le test SQL `Backend/tests/sql/oria_commerce_ticketing_wallet_c21_smoke_test.sql` couvre le split 7 000 = 500 de commission + 6 500 de net organisateur, la non-duplication des écritures, le suivi séparé des frais, la réservation/libération et l'inversion au remboursement.


## Statistiques marketplace et frontière de paiement — C22

La couche analytique C22 complète le portefeuille C21 sans modifier les métriques des événements Oria classiques.

- Le suivi public des visites est dédupliqué par événement, visiteur pseudonyme haché et journée UTC. Le navigateur génère un identifiant aléatoire ; seul son hash SHA-256 est enregistré. Aucune adresse IP n'est utilisée pour cette mesure.
- Des triggers idempotents enregistrent le début d'une commande web, le passage d'une commande marketplace à `paid`, et chaque ticket effectivement contrôlé. Les événements hors marketplace sont exclus.
- La RPC `oria_commerce_ticketing_event_analytics_get_v1` est réservée aux membres actifs owner/admin/operator de l'organisation ; elle restitue les vues, débuts de commande, commandes et billets payés, check-ins et taux de conversion.
- Le frontend utilise `POST /public/commerce/events/{slug}/track-view` et `GET /commerce/events/{event_id}/analytics`.

Le connecteur de paiement est isolé derrière `Backend/app/services/oria_commerce_ticketing_payments.py`. Le mode par défaut `TICKETING_PAYMENT_ADAPTER=manual` expose les instructions de transfert Mobile Money existantes. Toute tentative de sélectionner `ebilling` / `ebilling_payin` échoue avant la création d'une réservation tant que le connecteur n'est pas implémenté et validé. La déclaration du payeur ne marque jamais une commande comme payée : seuls les mécanismes existants de confirmation backend émettent les billets. Le PAYIN automatique, les callbacks signés et l'enquête de statut restent à construire avec les accès marchands réels.

La migration `Backend/oria_commerce_ticketing_analytics_c22.sql` s'applique après C21. Elle est testée avec `Backend/tests/sql/oria_commerce_ticketing_analytics_c22_smoke_test.sql` dans la CI isolée ; elle n'est pas appliquée automatiquement sur la base de production.

