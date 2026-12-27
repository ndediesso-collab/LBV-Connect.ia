# Site de billetterie autonome

Frontend Next.js séparé de l'interface Oria. Il réutilise le backend FastAPI et la base Supabase existants pour les événements, commandes, réservations, billets et QR codes.

## Lancer en local

Depuis la racine du dépôt :

    cd TicketingSite
    npm install

Créer `TicketingSite/.env.local` avec :

    NEXT_PUBLIC_API_URL=https://lbv-connect-api.onrender.com
    NEXT_PUBLIC_SITE_URL=http://localhost:3000
    NEXT_PUBLIC_SUPABASE_URL=https://your-project.supabase.co
    NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=your-supabase-publishable-key

Puis lancer :

    npm run dev

Le site sera accessible sur `http://localhost:3000`.

## Déploiement Vercel

Créer un nouveau projet Vercel lié au même dépôt et choisir `TicketingSite` comme **Root Directory**. Le frontend et le service backend restent deux déploiements distincts.

Variables d'environnement du frontend :

- `NEXT_PUBLIC_API_URL` : URL publique du backend FastAPI.
- `NEXT_PUBLIC_SITE_URL` : URL publique du nouveau site.
- `NEXT_PUBLIC_SUPABASE_URL` et `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` : projet Supabase partagé utilisé pour l'authentification des organisateurs.

Pour autoriser le nouveau domaine à appeler l'API, définir côté backend Render la variable `TICKETING_SITE_ORIGINS` avec la ou les origines exactes, séparées par des virgules (par exemple `https://billetterie.ton-domaine.ga`). Ne pas mettre de chemin après le nom de domaine. Le backend doit être redéployé avec cette variable.

## API réutilisée

- `GET /public/commerce/events?limit=24` : catalogue public des événements à venir.
- `GET /public/commerce/events/{slug}` : détail d'un événement et ses catégories de billets.
- `POST /public/commerce/events/{slug}/orders` : création de commande et réservation de stock.
- `POST /public/commerce/orders/payment-submission` : déclaration du paiement manuel actuel.
- `GET /public/commerce/orders/{access_token}` : consultation privée d'une commande via son jeton aléatoire.
- `GET /public/commerce/orders/{access_token}/tickets.pdf` : téléchargement des billets après validation.

## État du paiement

Le checkout utilise provisoirement le mécanisme actuel Airtel Money / Moov Money avec validation par l'organisateur. Aucune intégration eBilling n'a été activée : elle sera développée uniquement après vérification des identifiants marchands, du protocole d'authentification, du parcours de retour, des webhooks/signatures, des statuts de facture, des frais et des conditions de reversement.

## Périmètre actuel

Ce premier lot couvre le catalogue public et l'achat de billets. Le tableau de bord organisateur, la gestion complète des événements et le scanner seront ajoutés ensuite en réutilisant les routes privées existantes, avec une expérience visuelle indépendante. Le domaine et le nom définitifs de la plateforme restent à choisir.

Le backend reste partagé avec Oria : ce projet est un frontend indépendant, pas encore une infrastructure indépendante.