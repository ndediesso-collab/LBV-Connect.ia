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

## Supabase et réutilisation d'Oria Commerce

ORIA TICKET utilise le **même projet Supabase LBV-Connect.ia**, les mêmes comptes Supabase Auth et le moteur de billetterie **Oria Commerce déjà en place**. Les tables métier existantes restent la source de vérité : événements, catégories de billets, commandes, billets, réservations et opérations associées continuent d'utiliser les tables et fonctions `public.oria_commerce_*` existantes.

Il ne faut **ni déplacer, ni renommer, ni dupliquer** ces tables dans un nouveau schéma `oria_ticket`. Le site indépendant est une nouvelle interface Next.js qui appelle les routes FastAPI Oria Commerce. Les écrans participants et organisateurs n'ont pas besoin de connaître l'interface historique d'Oria.

Les migrations complémentaires de cette branche (portefeuille/commissions et statistiques marketplace) ne doivent ajouter que les éléments réellement absents et nécessaires à ces fonctions spécifiques. Elles ne doivent jamais recréer les tables événements, commandes ou billets déjà gérées par Oria Commerce. Les parcours Oria classiques doivent continuer à fonctionner sans changement de comportement.
## Déploiement Vercel

Créer un projet Vercel distinct lié au même dépôt et choisir `TicketingSite` comme **Root Directory**. Le backend reste déployé séparément sur son service actuel.

Pour autoriser les appels navigateur vers le backend, définir côté Render la variable `TICKETING_SITE_ORIGINS` avec l'origine exacte du nouveau site, par exemple `https://billetterie.ton-domaine.ga`. Plusieurs origines peuvent être séparées par des virgules. Redéployer le backend après avoir configuré cette variable.

Le nom officiel de la plateforme est **ORIA TICKET**. Le domaine définitif reste à configurer avant la mise en ligne.

## Fonctionnalités du site indépendant

- Accueil centré directement sur l'agenda des événements à venir, et non sur une simple landing page.
- Catalogue public trié chronologiquement par date et heure, avec recherche par nom d'événement, lieu et description.
- Page séparée `/archives` : les événements sortent automatiquement de l'agenda à l'heure de fin (ou à l'heure de début si aucune heure de fin n'a été renseignée) et apparaissent dans les archives, du plus récent au plus ancien.
- Les événements créés depuis l'espace organisateur sont enregistrés par la RPC marketplace existante d'Oria Commerce ; après publication, ils apparaissent automatiquement dans l'agenda public.
- Les liens directs vers des événements terminés ne permettent plus de créer une commande ni d'obtenir un devis de paiement.
- Espace organisateur conservant les parcours Oria Commerce : inscription et connexion Supabase, organisations, création/édition/publication d'événements, catégories de billets, commandes, validation manuelle de paiement, remboursements et livraison des billets.
- Contrôle d'accès par QR code, générateur d'affiches et de QR promotionnels, statistiques par événement, portefeuille organisateur et demandes de reversement.
- Administration financière protégée côté backend.
- Les événements, catégories, commandes, billets, réservations, comptes et données financières restent dans les tables et RPC Oria Commerce existantes. Aucun moteur de billetterie parallèle n'est créé.

Les événements terminés restent consultables dans les archives publiques. Les commandes, remboursements, billets et journaux financiers ne sont jamais supprimés par l'archivage. Une durée de retrait ultérieur des pages d'archives devra être définie avant d'ajouter une purge automatique.

## API utilisée

- `GET /public/commerce/events?limit=100` : agenda public des événements à venir, triés par date/heure.
- `GET /public/commerce/events/past?limit=100` : archives publiques des événements terminés, triés du plus récent au plus ancien.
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

Tarification MarzPay Gabon (référence publique consultée le 29 décembre 2026) : 2,5 % sur les encaissements Mobile Money réussis (minimum 10 XAF) et 2,0 % sur les décaissements réussis (minimum 10 XAF). Les tarifs contractuels d'un compte marchand peuvent différer. Le backend ne doit jamais coder ces taux en dur : il interroge `GET /collect-money/charges` pour calculer les frais payés par l'acheteur et `GET /send-money/charges` pour calculer les frais payés par l'organisateur, puis affiche le devis exact avant confirmation. Les frais d'encaissement sont ajoutés au checkout de l'acheteur ; les frais de retrait sont ajoutés au débit du portefeuille organisateur. Ces frais MarzPay sont indépendants de la commission ORIA TICKET de 250 XAF par billet payé.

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
