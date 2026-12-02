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
- Dans C3.1, les messages entrants étaient rattachés à un assistant global configuré par `ORIA_WHATSAPP_ASSISTANT_SLUG`. C3.2 remplace cette sélection globale par une association indépendante par entreprise.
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

- Cette description correspond à la version historique C3.1. Le chantier C3.2 ci-dessous remplace la liaison globale par des connexions propres à chaque entreprise.
- Le premier webhook traite les messages texte et les réponses interactives simples. Les médias, notes vocales et pièces jointes entrantes ne sont pas encore interprétés par l'assistant.
- Le parcours conversationnel WhatsApp utilise le système générique de demandes de l'assistant déjà existant. Le raccordement d'un brouillon IA à une commande C3 structurée (type de billet, quantité, événement) doit être fait explicitement avant de considérer qu'une conversation crée directement une commande de billetterie.
- L'API WhatsApp réelle ne sera active qu'après configuration des variables Render, validation du webhook côté Meta et abonnement au champ `messages`.

### Tests

- `Backend/tests/test_oria_whatsapp_cloud.py` teste la vérification HMAC, la normalisation du numéro, l'envoi Graph API simulé et la vérification du challenge webhook.
- Le workflow CI compile les nouveaux modules Assistant / WhatsApp et exécute ces tests hors ligne.


## WhatsApp Business multi-entreprises — C3.2

### Décision produit

Chaque propriétaire connecte son propre compte WhatsApp Business depuis son espace ORIA. Il ne voit ni identifiant Meta, ni jeton API, ni webhook, ni variable serveur. L'interface lui propose une action « Connecter mon WhatsApp » et affiche ensuite le numéro et l'état de connexion.

Une connexion relie :
- le propriétaire Commerce et son portefeuille/pack ORIA ;
- une entreprise Commerce ;
- un assistant public appartenant au même propriétaire ;
- le Messaging Account Meta et son phone_number_id.

Le propriétaire doit disposer d'un pack Assistant ORIA actif et autorisé (Pro ou Business). La consommation de l'assistant continue d'être débitée du portefeuille de ce propriétaire. La connexion est limitée à une entreprise, un assistant et un numéro WhatsApp dans cette première version ; les connexions supplémentaires nécessiteront une évolution du modèle.

### Architecture technique

- Une seule application Meta ORIA et un seul webhook public reçoivent les événements des entreprises raccordées.
- Embedded Signup v5 (version publiée le 20 octobre 2026) renvoie les informations de session. Le champ messaging_account_ids est utilisé à la place de l'ancien waba_id ; phone_number_id, business_id et is_on_biz_app sont également lus. Une seule Messaging Account est acceptée par entreprise dans ce premier lot afin d'éviter toute association ambiguë.
- Le serveur échange immédiatement le code temporaire (validité 30 secondes) contre le business integration system user token, abonne l'application ORIA au Messaging Account, puis finalise l'inscription du numéro quand le parcours l'exige.
- Si Meta indique is_on_biz_app=true (coexistence WhatsApp Business App), l'inscription du numéro est déjà gérée par le parcours Meta et ORIA ne rappelle pas l'API /{phone_number_id}/register.
- Pour une connexion Cloud API standard, ORIA conserve temporairement l'état pending_pin et demande au propriétaire de choisir le PIN de vérification en deux étapes à 6 chiffres. Le PIN n'est pas stocké par ORIA ; il est transmis uniquement à Meta lors de l'inscription.
- Les jetons client sont chiffrés avec Fernet avant stockage. Ils ne sont jamais retournés par les routes API et ne sont jamais envoyés au navigateur. La date d'expiration renvoyée par Meta est conservée ; une connexion dont le jeton a expiré est désactivée automatiquement et le propriétaire doit reconnecter son compte.
- Le webhook identifie l'entreprise à partir du phone_number_id, charge l'assistant lié à cette connexion et utilise le jeton de cette entreprise pour répondre.
- La livraison d'un billet après validation du paiement récupère la connexion WhatsApp de l'entreprise associée à la commande et envoie le PDF depuis le numéro correspondant. Une erreur d'envoi ne remet jamais en cause le paiement ni l'émission des billets ; le fallback de livraison reste disponible.
- Les tables de connexion ont RLS activé, aucun droit direct pour anon ou authenticated, et les changements sont opérés côté backend avec le rôle serveur. Un trigger contrôle que le numéro, l'entreprise et l'assistant appartiennent bien au même propriétaire.

### Routes propriétaires

- GET /assistant/whatsapp/config : retourne uniquement les paramètres publics nécessaires à l'ouverture du SDK Meta.
- GET /assistant/whatsapp/connection?business_id=... : retourne un statut utilisateur sans jeton ni identifiant technique.
- POST /assistant/whatsapp/connect : reçoit côté serveur le code temporaire Embedded Signup et les informations de session v5.
- POST /assistant/whatsapp/complete-registration : finalise une connexion standard avec le PIN choisi par le propriétaire.
- DELETE /assistant/whatsapp/connection?business_id=... : se désabonne côté Meta puis déconnecte l'entreprise.

### Configuration backend Render

Ajouter les paramètres suivants au service backend uniquement :

| Variable | Usage |
| --- | --- |
| ORIA_WHATSAPP_META_APP_ID | Identifiant public de l'application Meta ORIA |
| ORIA_WHATSAPP_META_CONFIG_ID | Identifiant de configuration Facebook Login for Business / WhatsApp Embedded Signup |
| ORIA_WHATSAPP_APP_SECRET | Secret Meta utilisé pour le code exchange serveur et la validation HMAC du webhook |
| ORIA_WHATSAPP_WEBHOOK_VERIFY_TOKEN | Secret de vérification du webhook défini par ORIA |
| ORIA_WHATSAPP_SESSION_SECRET | Secret serveur pour dériver les sessions visiteur |
| ORIA_WHATSAPP_TOKEN_ENCRYPTION_KEY | Clé Fernet privée de chiffrement des jetons client ; sauvegarder hors de Git |
| ORIA_WHATSAPP_GRAPH_API_VERSION | Version Graph API, par défaut v27.0 |

Les anciennes variables globales ORIA_WHATSAPP_ACCESS_TOKEN, ORIA_WHATSAPP_PHONE_NUMBER_ID et ORIA_WHATSAPP_ASSISTANT_SLUG ne sont plus la source d'identité pour les connexions multi-entreprises C3.2. Elles ne doivent pas être utilisées pour router les conversations des clients.

### Préparation Meta obligatoire avant ouverture aux clients

1. Enregistrer ORIA comme Tech Provider / Tech Partner dans le parcours Meta requis.
2. Configurer Facebook Login for Business avec une configuration WhatsApp Embedded Signup v5, le bon domaine HTTPS et les permissions requises.
3. Faire approuver l'application Meta et demander l'accès avancé nécessaire, notamment pour la gestion et la messagerie WhatsApp.
4. Configurer le webhook https://lbv-connect-api.onrender.com/webhooks/whatsapp, avec le verify token ORIA. Dans les champs Webhooks de l'application Meta, s'abonner obligatoirement à account_update (exigé pour Embedded Signup) et à messages ; puis abonner l'application ORIA au Messaging Account de chaque entreprise pendant l'onboarding.
5. Tester une connexion standard et un numéro WhatsApp Business App en coexistence avant la mise à disposition générale.

### Limites restant à traiter

- L'application Meta ORIA, sa configuration Embedded Signup v5, les autorisations avancées et la validation Tech Provider restent des prérequis externes. Le code ne peut pas les activer à lui seul.
- Les messages entrants utilisent toujours le moteur conversationnel générique Assistant ORIA. Un brouillon de demande confirmé n'est pas encore transformé automatiquement en commande de billetterie C3 structurée (événement, catégorie, quantité) ; cette liaison doit rester un chantier séparé.
- Les modèles Utility WhatsApp sont propres au compte/à l'entreprise Meta. La livraison d'un PDF hors fenêtre de service de 24 h doit s'appuyer sur un modèle approuvé dans le Messaging Account du propriétaire. La création et l'approbation de ce modèle pour chaque entreprise doivent être automatisées ou prévues comme étape de raccordement ; sans modèle approuvé, l'échec d'envoi conserve la validation et le fallback manuel.
- Les événements de média, notes vocales et pièces jointes entrantes ne sont pas encore interprétés.
- La CI vérifie l'isolation SQL, l'absence d'accès direct aux jetons, le chiffrement, les transitions standard/coexistence et le code Python hors ligne. Elle ne peut pas remplacer un essai réel sur l'application Meta approuvée.

### Migration

Après les fondations C1/C2/C3 et la migration Assistant qui ajoute oria_assistants.archived_at, exécuter :

1. Backend/oria_commerce_c32_whatsapp_multitenant.sql

Ne pas rejouer les migrations C1/C2/C3.
