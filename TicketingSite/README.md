# Site de billetterie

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

Dans Supabase Auth, ajouter le domaine de billetterie et `http://localhost:3000/**` à la liste des URL de redirection autorisées. Vérifier également que l'inscription par e-mail est autorisée pour les futurs organisateurs.

## Déploiement Vercel

Créer un projet Vercel distinct lié au même dépôt et choisir `TicketingSite` comme **Root Directory**. Le backend reste déployé séparément sur son service actuel.

Pour autoriser les appels navigateur vers le backend, définir côté Render la variable `TICKETING_SITE_ORIGINS` avec l'origine exacte du nouveau site, par exemple `https://billetterie.ton-domaine.ga`. Plusieurs origines peuvent être séparées par des virgules. Redéployer le backend après avoir configuré cette variable.

Le nouveau domaine et le nom de marque restent des valeurs à remplacer avant la mise en ligne. Le nom `BILLETS.` est provisoire.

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

Le backend utilise une frontière d'adaptateur (`Backend/app/services/oria_commerce_ticketing_payments.py`). Le mode `manual` reste le seul mode de checkout activé tant que le compte marchand, les clés et les callbacks ne sont pas validés. Un premier client API MarzPay est préparé dans `Backend/app/services/marzpay_client.py` : authentification HTTP Basic, aperçu des frais PAYIN/PAYOUT, création de collecte, demande de décaissement et vérification HMAC des webhooks. Ce client n'est pas encore raccordé au cycle de commande C21/C3 : il ne faut donc pas activer un mode de paiement MarzPay ni envoyer de vrais décaissements à ce stade. La documentation MarzPay consultée liste uniquement Airtel Money au Gabon ; Moov Money n'est pas annoncé pour ce marché. Les routes de décaissement exigent une IP serveur autorisée et une souscription Send Money active.

Règle commerciale validée : seuls les événements explicitement marqués comme événements du nouveau site de billetterie sont concernés. Les événements Oria classiques, qui partagent le même moteur, restent hors de cette commission. Pour chaque billet payé sur le marketplace, la plateforme prélève 250 XAF, déduits du montant de la vente ; le solde net est attribué à l'organisateur. Les billets gratuits n'entraînent pas de commission. Le journal C21 enregistre chaque commande une seule fois et inverse la ventilation en cas de remboursement. Les frais du prestataire sont suivis séparément de la commission de 250 XAF ; leur affichage au client et leur règlement exacts seront raccordés après validation du barème MarzPay.

À la création, le backend inscrit l'événement dans le périmètre marketplace via une RPC propriétaire ; cette marque explicite protège les ventes Oria existantes contre toute commission non prévue. Les demandes de reversement sont créées avec réservation transactionnelle du solde. L'organisateur peut annuler une demande qui attend encore la vérification. Une demande ne déclenche pas de transfert réel : le circuit PAYOUT eBilling n'est pas raccordé et les demandes doivent rester en vérification manuelle jusqu'à l'autorisation contractuelle et technique du prestataire.

## Administration financière et sécurité

La page `/administration/finances` présente les totaux, les soldes par organisateur et les demandes de reversement. Elle est protégée côté backend par la variable d'environnement serveur `TICKETING_PLATFORM_ADMIN_USER_IDS`, une liste de UUID Supabase séparés par des virgules. Cette variable ne doit jamais être exposée dans le frontend ni remplacée par un simple contrôle visuel. Sans liste configurée, l'accès est refusé par défaut.

L'administration peut marquer un reversement en cours, ambigu, terminé ou en échec définitif. Une confirmation exige la référence du transfert ; un résultat ambigu ou un échec exige une note. Les montants restent réservés dans les états en cours/ambigus ; seul un échec définitif libère la réservation. Le statut terminé inscrit aussi le mouvement de décaissement dans le compte de compensation.

L'orchestration MarzPay PAYIN/PAYOUT, la confirmation des commandes par webhook, la ventilation des frais et les tests d'intégration avec le compte marchand restent à terminer. La console admin n'effectue donc aucun transfert Mobile Money réel : les demandes de retrait restent dans le circuit existant jusqu'à la mise en service contrôlée du prestataire.

Le frontend et l'identité de la billetterie sont indépendants. Le backend FastAPI, Oria Commerce, le projet Supabase et l'authentification restent partagés avec Oria. Les nouvelles fonctions de billetterie doivent étendre les services existants sans dupliquer ni casser les parcours Oria.

## Migration du portefeuille

Après C20, exécuter une seule fois `Backend/oria_commerce_ticketing_wallet_c21.sql` sur le projet Supabase partagé. Cette migration crée le journal, les ventilations de commandes, les demandes de reversement et les RPC privées du portefeuille. Elle reprend aussi une fois les anciennes commandes déjà payées ou remboursées.

La CI applique C20, C21 puis C22 sur PostgreSQL jetable et vérifie la création atomique des événements marketplace, la commission, l'idempotence, les remboursements, les transitions de reversement, les totaux de la console admin et les compteurs de visites/commandes/QR. Les migrations ne sont pas appliquées automatiquement en production.


Configuration serveur supplémentaire : `TICKETING_PAYMENT_ADAPTER=manual` pour le mode actuel ; `TICKETING_PLATFORM_ADMIN_USER_IDS` contient les UUID Supabase des administrateurs autorisés, séparés par des virgules. Ces variables ne doivent pas être préfixées par `NEXT_PUBLIC_`.


## Statistiques événementielles — C22

La page de gestion d'un événement affiche les vues uniques, débuts de commande, commandes payées, billets payés, entrées contrôlées et taux de conversion. Un identifiant aléatoire local est envoyé au backend, où il est haché avant stockage. La visite est comptée une fois par navigateur et par jour UTC ; aucune adresse IP n'est enregistrée par cette mesure. Les réservations, paiements confirmés et check-ins sont inscrits par des triggers idempotents, uniquement pour les événements inscrits dans le périmètre marketplace.

Après C21, exécuter une fois `Backend/oria_commerce_ticketing_analytics_c22.sql` sur la base partagée. Le smoke test `Backend/tests/sql/oria_commerce_ticketing_analytics_c22_smoke_test.sql` est exécuté par la CI sur PostgreSQL isolé. Ne pas appliquer en production avant revue et fenêtre de migration planifiée.
