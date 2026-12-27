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

## Paiement et commission

Le parcours de paiement eBilling n'est pas encore connecté. Le parcours manuel existant est conservé temporairement pour les tests et la compatibilité avec Oria Commerce. La future intégration PAYIN/USSD Push sera réalisée exclusivement côté backend : création de facture, callback signé et vérifié, puis émission automatique des billets après confirmation définitive.

Règle commerciale validée : la plateforme prélève 250 XAF par billet payé, quel que soit son prix. Cette commission est déduite du montant de la vente ; le solde net est attribué à l'organisateur. Les frais eBilling sont suivis séparément. Le modèle de portefeuille et de reversement PAYOUT reste à implémenter et à faire valider contractuellement par Digitech Africa.

## Limites du lot

Les pages de gestion avancée (édition complète d'événement, bannières, remboursements et outils de reporting) restent à compléter. Les tests de build et tests d'intégration en environnement réel n'ont pas encore été exécutés.

Le frontend et l'identité de la billetterie sont indépendants. Le backend FastAPI, Oria Commerce, le projet Supabase et l'authentification restent partagés avec Oria. Les nouvelles fonctions de billetterie doivent étendre les services existants sans dupliquer ni casser les parcours Oria.