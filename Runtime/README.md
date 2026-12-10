# Oria Runtime — Phase 5.3

Cette tranche étend le Runtime Windows de la Phase 5.2 avec la synchronisation des fichiers de projet vers le stockage privé Oria, les manifestes de fichiers, la vérification SHA-256 côté backend et les checkpoints atomiques.

Le Runtime analyse périodiquement les workspaces, filtre les secrets, les dossiers de dépendances et les liens, puis transfère les objets modifiés vers des URL temporaires signées. Le backend re-télécharge les objets et vérifie leur taille et leur empreinte avant de publier le manifeste comme checkpoint confirmé. Les suppressions sont représentées par des tombstones.

Une outbox SQLite conserve l'intention de synchronisation et son identifiant de requête pour réconcilier un transfert dont la réponse HTTP a été perdue. Les conflits de base de checkpoint sont signalés et ne sont pas rejoués automatiquement. Une restauration s'effectue dans un dossier temporaire ; chaque fichier est contrôlé par SHA-256 avant activation.

## Limites de cette tranche

- Le balayage de fichiers est périodique (polling), pas encore un watcher natif événementiel.
- Les transferts sont des fichiers entiers avec retries ; le protocole TUS/chunking et la reprise au milieu d'un gros fichier restent à réaliser.
- Le bail mono-écrivain complet, le handoff entre PC et l'interface de résolution des conflits relèvent de la Phase 5.4.
- La découverte de tous les projets cloud et l'hydratation guidée depuis l'interface Oria viendront dans les phases UX.
- Les tests fournis sont unitaires ; l'usage réel des URL signées, WSS, Supabase Storage et Render doit être vérifié dans l'environnement cible.

Le Runtime ne reçoit aucune clé `service_role`. Le backend garde les droits Storage et délivre uniquement des URL signées limitées aux objets nécessaires.
