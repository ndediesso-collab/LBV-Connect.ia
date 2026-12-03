# ORIA Assistant C8 — récupération e-mail et historique client

C8 complète C7 avec une récupération sur un nouvel appareil même lorsque le client n'a plus accès à son ancien navigateur.

## Parcours disponible

1. Le visiteur ouvre la boutique publique de l'assistant sur son nouvel appareil.
2. Il choisit **J'ai perdu mon ancien appareil** et saisit l'adresse e-mail qu'il avait communiquée lors d'une précédente conversation.
3. ORIA vérifie côté serveur si cette adresse est déjà associée à une fiche de ce même assistant. La réponse publique reste identique lorsqu'aucune fiche ne correspond.
4. Si une fiche unique correspond, un code à 8 chiffres est envoyé à l'adresse enregistrée.
5. Le code expire après 10 minutes, ne peut être utilisé qu'une fois et accepte au maximum cinq tentatives.
6. Après validation, ORIA marque l'adresse comme identité CRM vérifiée, rattache la nouvelle session à la fiche existante, transfère l'accès aux conversations précédentes de cet assistant et révoque les anciennes sessions navigateur de cette fiche.

Le parcours C7 par code généré sur un appareil déjà reconnu reste disponible. Les deux méthodes restaurent désormais le même historique de conversations.

## Sécurité et limites

- L'adresse saisie doit déjà exister comme adresse candidate dans la mémoire CRM C6 ou comme identité e-mail précédemment vérifiée.
- Aucune fusion n'est effectuée sur le seul nom, le téléphone candidat ou une adresse qui ne correspond pas à une fiche unique.
- Le code OTP en clair est généré et envoyé en mémoire uniquement. Seul un HMAC-SHA256 calculé avec le secret serveur est stocké en base.
- Les réponses publiques ne confirment pas l'existence d'une adresse dans le CRM.
- Limites d'envoi : 3 demandes par fiche et par adresse sur 15 minutes, 25 récupérations e-mail par jour pour la plateforme, 5 tentatives par challenge.
- La file e-mail Assistant conserve une réserve de 25 envois pour les OTP à l'intérieur du quota Brevo de 300/jour.
- La récupération e-mail n'est active que lorsque les variables de configuration Brevo et le secret HMAC sont présents. Le code de récupération C7 reste disponible indépendamment.

## Configuration Render

Configurer les variables suivantes sur le service Backend ORIA :

| Variable | Valeur |
| --- | --- |
| `ORIA_ASSISTANT_EMAIL_WORKER_ENABLED` | `1` |
| `ORIA_ASSISTANT_BREVO_API_KEY` | Clé API Brevo dédiée à ORIA Assistant |
| `ORIA_ASSISTANT_EMAIL_FROM` | Adresse expéditrice validée dans Brevo |
| `ORIA_ASSISTANT_RECOVERY_HMAC_KEY` | Secret aléatoire dédié, au moins 32 caractères |
| `ORIA_ASSISTANT_EMAIL_SENDER_NAME` | Facultatif, nom affiché de l'expéditeur |
| `ORIA_ASSISTANT_EMAIL_REPLY_TO` | Facultatif, adresse Reply-To autorisée |
| `ORIA_ASSISTANT_EMAIL_DAILY_LIMIT` | Facultatif, limite du worker e-mail ordinaire, plafonnée à 275 |

Ne jamais placer `ORIA_ASSISTANT_RECOVERY_HMAC_KEY` dans le frontend ou dans Git. Générer un secret aléatoire dédié dans le gestionnaire de secrets Render. Le changement de ce secret invalide les codes OTP déjà émis.

## Migration et vérification

Appliquer dans l'ordre :

1. Migrations Assistant / Commerce C1 à C6.
2. `Backend/oria_assistant_identity_recovery_c7.sql`.
3. `Backend/oria_assistant_identity_email_recovery_c8.sql`.

Dans la CI, le fixture Assistant et les smoke tests C1 à C8 sont exécutés sur PostgreSQL isolé. Ne jamais exécuter les fixtures `Backend/tests/sql/*fixture.sql` sur Supabase de production.

Après application sur un environnement de staging, vérifier :
- code reçu à une adresse qui correspond à un e-mail candidat ;
- réponse publique identique pour une adresse inconnue ;
- code invalide, expiration et cinq tentatives ;
- rattachement à la bonne fiche CRM et `verified_at` renseigné ;
- anciennes conversations visibles depuis la nouvelle session ;
- ancien jeton navigateur révoqué pour la fiche transférée ;
- fonctionnement des pièces jointes PDF liées aux conversations transférées.

Aucune migration ou configuration de production n'est exécutée par cette branche.
