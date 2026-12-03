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
- Le code OTP en clair est généré et transmis au worker e-mail en mémoire uniquement. Seul un HMAC-SHA256 est stocké en base ; sa clé est dérivée avec séparation de domaine du `SUPABASE_SERVICE_ROLE_KEY` déjà présent sur le backend, sauf si un secret dédié `ORIA_ASSISTANT_RECOVERY_HMAC_KEY` est fourni.
- Les réponses publiques ne confirment pas l'existence d'une adresse dans le CRM.
- Limites d'envoi : 3 demandes par fiche et par adresse sur 15 minutes, 25 récupérations e-mail par jour pour la plateforme, 5 tentatives par challenge.
- L'envoi OTP réutilise le worker e-mail ORIA Assistant existant : même configuration Brevo, même expéditeur, même Reply-To et même transport provider. Aucun second client Brevo ni aucune nouvelle clé API n'est créé pour C8.
- Le worker e-mail ordinaire est limité à 275 envois/jour et les OTP sont plafonnés à 25/jour par la migration C8, afin de rester dans le quota Brevo commun de 300/jour.
- La récupération e-mail nécessite que le worker e-mail ORIA Assistant déjà en place soit opérationnel et que le secret HMAC soit défini. Le code de récupération C7 reste disponible indépendamment.

## Configuration Render

Conserver la configuration Brevo déjà utilisée par le worker e-mail ORIA Assistant. Ne pas créer de deuxième compte, ne pas remplacer la clé existante et ne pas dupliquer les variables d'expéditeur.

Aucune nouvelle variable Render n'est obligatoire pour la clé HMAC : le backend dérive une clé dédiée à partir de son `SUPABASE_SERVICE_ROLE_KEY` existant, avec séparation de domaine cryptographique. Une surcharge facultative `ORIA_ASSISTANT_RECOVERY_HMAC_KEY` (au moins 32 caractères) peut être définie dans Render ; elle doit rester secrète et ne jamais être placée dans le frontend ou dans Git. Le worker existant doit déjà disposer de `ORIA_ASSISTANT_EMAIL_WORKER_ENABLED=1`, de `ORIA_ASSISTANT_BREVO_API_KEY` et de `ORIA_ASSISTANT_EMAIL_FROM`. Vérifier leur présence sans les remplacer. Une rotation du secret HMAC dédié ou de la clé Supabase invalide les OTP en attente ; leur durée de validité étant de 10 minutes, cela n'affecte pas les comptes clients.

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
