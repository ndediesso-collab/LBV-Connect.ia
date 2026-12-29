# ORIA TICKET — Plateforme de billetterie

Frontend Next.js autonome visuellement, connecté au backend FastAPI et au projet Supabase existants. L'interface Oria n'est pas utilisée par les participants ni par les organisateurs dans ce nouveau parcours.

## Démarrage local

Depuis la racine du dépôt :

    cd TicketingSite
    npm install
    cp .env.example .env.local
    npm run dev

Le site démarre sur `http://localhost:3000`.

## Variables d'environnement

- `NEXT_PUBLIC_API_URL` : URL publique du backend FastAPI existant.
- `NEXT_PUBLIC_SITE_URL` : URL du nouveau site, locale en développement et domaine définitif en production.
- `NEXT_PUBLIC_SUPABASE_URL` et `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` : projet Supabase partagé pour l'authentification des organisateurs.

Les clés privées de service et les secrets de paiement ne doivent jamais être placés dans les variables `NEXT_PUBLIC_*` ni dans le navigateur.

## Séparation des données Supabase

Le site ORIA TICKET restera connecté au projet Supabase `LBV-Connect.ia`, mais ses données métier devront être stockées dans un schéma PostgreSQL dédié `oria_ticket`. Le schéma sera réservé aux accès serveur du backend FastAPI et ne sera pas exposé directement au Data API du navigateur. Supabase Auth (`auth.users`) restera partagé pour les comptes organisateurs. Les tables et parcours historiques d'ORIA dans `public` ne devront pas être déplacés, renommés ou modifiés.

**État actuel :** cette séparation est une étape à réaliser avant la mise en production. Les migrations C21 à C24 présentes dans cette branche utilisent encore des objets `public.oria_commerce_ticketing_*` et s'appuient sur les tables métier `public.oria_commerce_*`. Elles doivent être adaptées à `oria_ticket` et les appels backend doivent être migrés et testés avant toute application en production. Ne pas appliquer ces migrations en production dans leur état actuel.

Dans Supabase Auth, ajouter le domaine de billetterie et `http://localhost:3000/**` à la liste des URL de redirection autorisées. Vérifier également que l'inscription par e-mail est autorisée pour les futurs organisateurs.

## Déploiement Vercel

Créer un projet Vercel distinct lié au même dépôt et choisir `TicketingSite` comme **Root Directory**. Le backend reste déployé séparément sur son service actuel.

Pour autoriser les appels navigateur vers le backend, définir côté Render la variable `TICKETING_SITE_ORIGINS` avec l'origine exacte du nouveau site, par exemple `https://billetterie.ton-domaine.ga`. Plusieurs origines peuvent être séparées par des virgules. Redéployer le backend après avoir configuré cette variable.

Le nom officiel de la plateforme est **ORIA TICKET**. Le domaine définitif reste à configurer avant la mise en ligne.

## Fonctionnalités déjà amorcées

- Page publique listant les événements publiés.
- Page publique de réservation, choix de catégories, quantité et coordonnées acheteur/payeur.
- Lien public unique par événement et générateur d'affiche promotionnelle avec QR code téléchargeable.
- Création et connexion de comptes organisateurs via le projet Supabase partagé.
- Création de l'organisation organisatrice et création d'événements.
- Création de catégories de billets et publication d'un événement.
- Liste des commandes et validation manuelle des paiements.
- Contrôle des billets par QR code via caméra ou saisie manuelle.
- Espace portefeuille organisateur : solde disponible, ventes brutes, commissions, revenus nets, frais prestataire et historique des mouvements.
- Demandes de reversement Airtel Money / Moov Money avec réservation atomique du montant et annulation sécurisée tant que la demande n'est pas prise en charge.
- Réutilisation des PDF, QR codes, réservations et règles de stock du backend existant.

## API utilisée

- `GET /public/commerce/events?limit=24` : catalogue public (nouvelle route ajoutée dans cette branche).
- `GET /public/commerce/events/{slug}` : détail public et catégories disponibles.
- `POST /public/commerce/events/{slug}/orders` : réservation publique.
- `POST /public/commerce/orders/payment-submission` : déclaration de paiement manuel.
- `GET /public/commerce/orders/{access_token}` et `/tickets.pdf` : consultation et téléchargement de billets.
- `GET/POST /commerce/businesses` : organisations de l'organisateur.
- `GET/POST /commerce/businesses/{business_id}/events` : événements.
- `GET/POST /commerce/events/{event_id}/ticket-types` : catégories.
- `GET /commerce/events/{event_id}/orders` et `POST .../validate-payment` : suivi et validation.
- `POST /commerce/events/{event_id}/check-in` : contrôle d'accès QR.
- `GET /commerce/events/{event_id}/analytics` : vues uniques, débuts de commande, achats et contrôles QR.
- `POST /public/commerce/events/{slug}/track-view` : comptage public des visites, dédupliqué côté serveur.

## Paiement et commission

Le backend utilise une frontière d'adaptateur (`Backend/app/services/oria_commerce_ticketing_payments.py`). Le mode `manual` reste le mode par défaut. Un parcours MarzPay est raccordé dans cette branche derrière `TICKETING_PAYMENT_ADAPTER=marzpay` : devis PAYIN avant paiement, USSD Push Airtel, référence unique, suivi de tentative, webhook HMAC signé et émission des billets uniquement après confirmation finale et rapprochement exact du montant net. Les frais PAYIN sont ajoutés au prix des billets et annoncés avant le lancement USSD ; le supplément reste distinct du total de vente utilisé par C21 pour calculer la commission de 250 XAF et le solde organisateur. La documentation officielle actuellement consultée répertorie Airtel Money pour le Gabon, pas Moov Money. Les demandes Moov sont donc désactivées en mode MarzPay.

Règle commerciale validée : seuls les événements explicitement marqués comme événements du nouveau site de billetterie sont concernés. Les événements Oria classiques, qui partagent le même moteur, restent hors de cette commission. Pour chaque billet payé sur le marketplace, la plateforme prélève 250 XAF, déduits du montant de la vente ; le solde net est attribué à l'organisateur. Les billets gratuits n'entraînent pas de commission. Le journal C21 enregistre chaque commande une seule fois et inverse la ventilation en cas de remboursement. Les frais du prestataire sont suivis séparément de la commission de 250 XAF ; leur affichage au client et leur règlement exacts seront raccordés après validation du barème MarzPay.

À la création, le backend inscrit l'événement dans le périmètre marketplace via une RPC propriétaire ; cette marque explicite protège les ventes Oria existantes contre toute commission non prévue. En mode MarzPay, le portefeuille C21 demeure la source de vérité : chaque organisateur demande le montant qu'il souhaite recevoir, saisit le numéro Airtel du bénéficiaire au moment du retrait, et le serveur interroge le devis de frais MarzPay. C24 réserve atomiquement le montant à recevoir plus les frais. Le transfert est exécuté avec Send Money puis confirmé par `disbursement.completed` ; `disbursement.failed/cancelled` libère la réservation. Les résultats ambigus restent réservés pour rapprochement et ne déclenchent jamais de second transfert automatique.

## Administration financière et sécurité

La page `/administration/finances` présente les totaux, les soldes par organisateur et les demandes de reversement. Elle est protégée côté backend par la variable d'environnement serveur `TICKETING_PLATFORM_ADMIN_USER_IDS`, une liste de UUID Supabase séparés par des virgules. Cette variable ne doit jamais être exposée dans le frontend ni remplacée par un simple contrôle visuel. Sans liste configurée, l'accès est refusé par défaut.

L'administration peut marquer un reversement en cours, ambigu, terminé ou en échec définitif. Une confirmation exige la référence du transfert ; un résultat ambigu ou un échec exige une note. Les montants restent réservés dans les états en cours/ambigus ; seul un échec définitif libère la réservation. Le statut terminé inscrit aussi le mouvement de décaissement dans le compte de compensation.

Les appels API et les migrations C23/C24 sont préparés et couverts par des tests hors ligne et des smoke tests SQL dans la CI. Aucun compte marchand MarzPay n'est connecté dans l'environnement d'hébergement et aucun paiement ou retrait réel n'a encore été testé. Les transferts PAYOUT restent verrouillés tant que `MARZPAY_PAYOUT_ENABLED=false` ; ils ne doivent être activés qu'après activation Send Money, abonnement produit et autorisation de l'IP publique du backend par MarzPay.

Le frontend et l'identité de la billetterie sont indépendants. Le backend FastAPI, Oria Commerce, le projet Supabase et l'authentification restent partagés avec Oria. Les nouvelles fonctions de billetterie doivent étendre les services existants sans dupliquer ni casser les parcours Oria.

## Migration du portefeuille

Après C20, exécuter une seule fois `Backend/oria_commerce_ticketing_wallet_c21.sql` sur le projet Supabase partagé. Cette migration crée le journal, les ventilations de commandes, les demandes de reversement et les RPC privées du portefeuille. Elle reprend aussi une fois les anciennes commandes déjà payées ou remboursées.

La CI applique C20, C21 puis C22 sur PostgreSQL jetable et vérifie la création atomique des événements marketplace, la commission, l'idempotence, les remboursements, les transitions de reversement, les totaux de la console admin et les compteurs de visites/commandes/QR. Les migrations ne sont pas appliquées automatiquement en production.


Configuration serveur supplémentaire : `TICKETING_PAYMENT_ADAPTER=manual` pour le mode actuel ; `TICKETING_PLATFORM_ADMIN_USER_IDS` contient les UUID Supabase des administrateurs autorisés, séparés par des virgules. Ces variables ne doivent pas être préfixées par `NEXT_PUBLIC_`.


## Statistiques événementielles — C22

La page de gestion d'un événement affiche les vues uniques, débuts de commande, commandes payées, billets payés, entrées contrôlées et taux de conversion. Un identifiant aléatoire local est envoyé au backend, où il est haché avant stockage. La visite est comptée une fois par navigateur et par jour UTC ; aucune adresse IP n'est enregistrée par cette mesure. Les réservations, paiements confirmés et check-ins sont inscrits par des triggers idempotents, uniquement pour les événements inscrits dans le périmètre marketplace.

Après C21, exécuter une fois `Backend/oria_commerce_ticketing_analytics_c22.sql` sur la base partagée. Le smoke test `Backend/tests/sql/oria_commerce_ticketing_analytics_c22_smoke_test.sql` est exécuté par la CI sur PostgreSQL isolé.\n\nAprès validation du parcours MarzPay, appliquer dans l'ordre `Backend/oria_commerce_ticketing_marzpay_c23.sql`, puis `Backend/oria_commerce_ticketing_marzpay_payout_c24.sql`. Leurs tests sont `Backend/tests/sql/oria_commerce_ticketing_marzpay_c23_smoke_test.sql` et `Backend/tests/sql/oria_commerce_ticketing_marzpay_c24_smoke_test.sql`. La CI les applique uniquement sur PostgreSQL jetable. Aucune migration n'est appliquée automatiquement en production.


## Configuration serveur MarzPay

Configurer uniquement côté backend (jamais en `NEXT_PUBLIC_*`) :

- `TICKETING_PAYMENT_ADAPTER=marzpay` pour activer le parcours PAYIN après les tests sandbox ; conserver `manual` tant que les clés ne sont pas prêtes.
- `MARZPAY_API_KEY` et `MARZPAY_API_SECRET` : identifiants marchands.
- `MARZPAY_WEBHOOK_SECRET` : secret HMAC du webhook MarzPay.
- `MARZPAY_WEBHOOK_URL` : URL HTTPS publique de `/public/commerce/webhooks/marzpay`.
- `MARZPAY_API_BASE_URL` : optionnel, par défaut `https://wallet.wearemarz.com/api/v1`.
- `MARZPAY_PAYOUT_ENABLED=true` uniquement lorsque Send Money est activé sur le compte, que l'IP publique du backend est autorisée et que les essais de retrait ont été validés ; valeur par défaut `false`.

La documentation MarzPay actuelle indique Airtel Money pour le Gabon. Moov Money n'est pas documenté sur ce marché. Les retraits utilisent le devis serveur `GET /send-money/charges` et l'appel `POST /send-money`. Ne pas saisir de secrets API dans les issues, commits ou conversations.
