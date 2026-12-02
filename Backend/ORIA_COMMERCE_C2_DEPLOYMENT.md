# ORIA Commerce C2 — déploiement et validation

## État du chantier

- C1 : fondations entreprise, membres et invitations.
- C2 : fiches clients, identités par canal et historique commercial.
- API : routeur C2 enregistré sur `/commerce`.
- Frontend : espace CRM disponible sur `/commerce`.
- Les migrations sont manuelles ; aucun script SQL n'est lancé au démarrage du backend.
- Les pipelines CI travaillent uniquement sur un PostgreSQL temporaire. Ils ne se connectent pas au projet Supabase de l'application.

## 1. Choisir le bon chemin SQL

### Projet Supabase où C1 est déjà installé

C'est le cas du projet ORIA existant décrit dans le suivi du chantier.

1. Faire une sauvegarde Supabase avant toute migration.
2. Dans le SQL Editor du projet cible, exécuter dans cet ordre :
   - `oria_commerce_c1_phone_regex_fix.sql`
   - `oria_commerce_c2_customers.sql`
3. Ne pas réexécuter `oria_commerce_c1_foundation.sql` sur cette base : ses tables et fonctions existent déjà.

Le correctif C1 remplace la validation du numéro E.164 avec une expression compatible avec la syntaxe POSIX de PostgreSQL. Il ne supprime aucune entreprise, invitation ni adhésion.

### Nouveau projet Supabase vierge

Exécuter dans cet ordre :

1. `oria_commerce_c1_foundation.sql`
2. `oria_commerce_c2_customers.sql`

Le script `oria_commerce_c1_phone_regex_fix.sql` n'est pas nécessaire ici, car la version C1 présente sur cette branche contient déjà la regex corrigée.

## 2. Vérifier les tables après migration

Les trois tables CRM attendues sont :

- `oria_commerce_customers`
- `oria_commerce_customer_identities`
- `oria_commerce_customer_activities`

Contrôle RLS :

```sql
select
    c.relname as table_name,
    c.relrowsecurity as rls_enabled
from pg_class c
join pg_namespace n on n.oid = c.relnamespace
where n.nspname = 'public'
  and c.relname in (
      'oria_commerce_customers',
      'oria_commerce_customer_identities',
      'oria_commerce_customer_activities'
  )
order by c.relname;
```

Les trois lignes doivent afficher `rls_enabled = true`.

Contrôle des RPC C2 :

```sql
select
    p.proname,
    p.prosecdef as security_definer,
    p.proconfig
from pg_proc p
join pg_namespace n on n.oid = p.pronamespace
where n.nspname = 'public'
  and p.proname like 'oria_commerce_customer_%_v1'
order by p.proname;
```

Les sept RPC C2 doivent être présentes, avec `security_definer = true` et `search_path=pg_catalog, public`.

Les tables ne doivent pas accorder de lecture directe aux rôles `anon`, `authenticated` ou `service_role`. L'accès passe par les RPC privées appelées par le backend.

## 3. Routes API C2

Toutes les routes exigent un jeton Supabase Bearer valide. L'identité utilisateur est toujours dérivée du jeton vérifié côté serveur.

| Méthode | Route | Fonction |
|---|---|---|
| POST | `/commerce/businesses/{business_id}/customers` | Créer une fiche client |
| GET | `/commerce/businesses/{business_id}/customers` | Lister, rechercher, filtrer et paginer |
| GET | `/commerce/businesses/{business_id}/customers/{customer_id}` | Lire une fiche et ses identités |
| PATCH | `/commerce/businesses/{business_id}/customers/{customer_id}` | Modifier la fiche ou le statut |
| POST | `/commerce/businesses/{business_id}/customers/{customer_id}/identities` | Ajouter une identité par canal |
| GET | `/commerce/businesses/{business_id}/customers/{customer_id}/activities` | Lire l'historique |
| POST | `/commerce/businesses/{business_id}/customers/{customer_id}/activities` | Ajouter une interaction |

Rôles :

- `owner`, `admin`, `operator` : lecture et écriture CRM.
- `reader` : lecture seule.

Les identités sont uniques par entreprise, canal, type et valeur normalisée. Le même numéro sur WhatsApp et Instagram peut être rattaché à la même fiche, mais les identités entre canaux ne sont jamais fusionnées automatiquement.

## 4. Validation HTTP/Supabase sur un projet isolé

Le test `tests/test_oria_commerce_supabase_integration.py` couvre maintenant C1 et C2 via FastAPI et Supabase réels.

Il nécessite un projet Supabase de test distinct de la production, deux utilisateurs de test dédiés et les variables suivantes :

- `ORIA_COMMERCE_TEST_SUPABASE_ISOLATED=1`
- `ORIA_COMMERCE_TEST_SUPABASE_URL`
- `ORIA_COMMERCE_TEST_SUPABASE_SERVICE_ROLE_KEY`
- `ORIA_COMMERCE_TEST_PROJECT_REF`
- `ORIA_COMMERCE_PRODUCTION_PROJECT_REF`
- `ORIA_COMMERCE_TEST_OWNER_ACCESS_TOKEN`
- `ORIA_COMMERCE_TEST_OWNER_USER_ID`
- `ORIA_COMMERCE_TEST_INVITEE_ACCESS_TOKEN`
- `ORIA_COMMERCE_TEST_INVITEE_USER_ID`

Les deux comptes de test doivent porter les métadonnées serveur `app_metadata.oria_commerce_test=true` et `app_metadata.oria_commerce_test_project_ref=<test_ref>`, avec e-mail confirmé. Le test refuse un projet dont la référence correspond à la production.

Après avoir appliqué C1, son correctif si nécessaire, puis C2 sur ce projet isolé, lancer :

```bash
cd Backend
pytest -q tests/test_oria_commerce_supabase_integration.py
```

Le test crée et archive une entreprise dédiée ; il ne doit jamais être exécuté avec des identifiants de production.

## 5. Interface

Après déploiement du frontend, l'espace CRM est accessible à :

`/commerce`

Le lien est également présent dans l'en-tête de l'espace ORIA Assistant.

L'interface permet de créer une entreprise, gérer la base clients, filtrer et rechercher, afficher une fiche, ajouter des identités multi-canaux, suivre les interactions et modifier le statut d'un client.

## 6. Déploiement applicatif

La Pull Request C2 cible `chantier/oria-commerce`, pas `main`. Garder la PR en brouillon jusqu'à la validation HTTP/Supabase sur le projet isolé.

Après validation et fusion dans la branche de déploiement choisie :

1. Déployer le backend pour publier les routes `/commerce`.
2. Déployer le frontend pour publier `/commerce`.
3. Vérifier dans le navigateur avec un compte propriétaire, puis un compte lecteur.
4. Confirmer que le lecteur peut consulter mais ne peut ni créer ni modifier.
