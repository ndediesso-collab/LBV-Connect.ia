# Oria Runtime — fondation MSIX

**État : Phase 0 (audit et contrat de package). Ce dossier n'est pas encore un installateur prêt à distribuer.**

L'objectif est de remplacer l'installation cliente par script PowerShell par un package Windows MSIX distribué via Microsoft Store, tout en conservant l'architecture Oria existante :

- Oria Code reste l'interface web.
- Le Backend Oria reste responsable des utilisateurs, des appareils, des jetons et des missions.
- Le Runtime installé sur le PC continue de communiquer avec le Backend en HTTPS et WebSocket.
- OpenCode reste un processus enfant local contrôlé par Oria Runtime.

Le Store ne devient pas un intermédiaire dans l'exécution des missions.

## Dépendance tierce : OpenCode

Le moteur OpenCode est un composant tiers embarqué dans le Runtime. Le dépôt officiel `anomalyco/opencode` indique une licence MIT. Le package devra donc inclure le texte de licence et les mentions de copyright applicables, ainsi que les avis des autres dépendances redistribuées. La fiche Store et le README devront préciser qu'Oria Runtime est un produit Oria et qu'il n'est ni développé ni affilié à l'équipe OpenCode.

## Signature et coût

Pour un MSIX soumis et distribué par Microsoft Store, Microsoft signe automatiquement le package après certification. Aucun certificat de signature commercial n'est nécessaire à acheter ou à gérer pour cette voie.

Un certificat auto-signé peut servir aux essais sur le PC de développement uniquement. Il ne rend pas un MSIX téléchargé directement depuis notre site fiable pour les autres utilisateurs. Un MSIX distribué hors Store devra être signé avec un certificat approuvé par les appareils cibles.

La signature Microsoft résout principalement la confiance de distribution et SmartScreen. Elle ne garantit pas qu'un antivirus tiers ne signalera jamais le contenu d'un package. Il faudra aussi tester le Runtime et le binaire OpenCode eux-mêmes.

## Audit du dépôt au 12 décembre 2026

Le dossier `Oria_Runtime_MSIX_BuildKit` ne contenait jusqu'ici qu'un modèle PowerShell d'installation. Il n'existait pas encore de manifeste MSIX, de script de génération du package ni de workflow Windows dédié à sa validation.

Deux incohérences doivent être résolues avant de fabriquer un package testable :

1. Le modèle d'installation actuel attend de `OriaRuntime.exe` les modes `--self-test`, `--enrollment-token-file` et un démarrage sans argument.
2. Le point d'entrée Python actuellement versionné dans `Runtime/oria_runtime/__main__.py` attend une commande obligatoire parmi `enroll`, `run`, `status`, et utilise `--enrollment-token`. Il n'implémente pas les deux options précédentes.

Le binaire actuellement publié dans le payload Supabase n'est donc pas encore reproductible à partir du seul code source versionné, ou bien il provient d'un lanceur différent qui n'est pas présent dans le dépôt. Il faut retrouver et versionner ce contrat de build avant de créer un MSIX fiable.

## Architecture MSIX visée

Le Runtime sera un programme de bureau Win32 empaqueté en MSIX à **confiance complète** (medium integrity), et non une application UWP/AppContainer.

Le package devra déclarer la capacité restreinte `runFullTrust`, car il démarre OpenCode comme processus enfant et travaille sur les fichiers locaux de l'utilisateur. Cette capacité est soumise à la certification Microsoft Store.

Le manifeste prévoit une extension `windows.startupTask` pour le lancement à l'ouverture de session. L'utilisateur doit garder le contrôle du démarrage automatique via les paramètres de démarrage Windows. L'activation effective du démarrage automatique devra être testée sur Windows 10 et Windows 11.

Le dossier d'installation MSIX est en lecture seule. Les données modifiables ne doivent jamais être écrites dans ce dossier. Les éléments suivants doivent rester dans un emplacement utilisateur persistant, hors du package :

- `runtime.json` et les paramètres locaux ;
- les clés protégées par DPAPI, notamment la clé privée de l'appareil ;
- l'empreinte de la clé publique du serveur ;
- la base SQLite du Runtime, les journaux et les projets locaux.

Une mise à jour du package ne doit ni réinitialiser l'identité cryptographique de l'appareil, ni effacer les projets ou les checkpoints.

## Conditions de publication à vérifier

- L'inscription développeur Microsoft Store passe par `https://storedeveloper.microsoft.com/`. Le nouveau parcours d'inscription est gratuit.
- Oria étant distribué dans le cadre d'une activité commerciale, le type de compte à prévoir est **Entreprise**. Microsoft demande une vérification de l'entreprise (numéro D-U-N-S ou documents officiels) et des coordonnées professionnelles.
- La disponibilité et les modalités exactes de vérification pour une entreprise immatriculée au Gabon devront être confirmées dans le portail avant toute soumission.
- La capacité `runFullTrust` doit être justifiée dans les notes de certification.
- Le produit doit fournir une expérience de premier lancement testable, les coordonnées de support et une politique de confidentialité couvrant l'accès aux fichiers et les transferts vers les services Oria.

## Ordre de travail

### Phase 0 — audit et contrat de build

- [x] Relever le contenu actuel du kit MSIX.
- [x] Comparer les options attendues par l'installateur et le point d'entrée Python versionné.
- [ ] Identifier la source exacte du binaire `OriaRuntime.exe` actuellement diffusé.
- [ ] Versionner un build reproductible du Runtime et du moteur OpenCode, avec empreintes vérifiables.

### Phase 1 — génération locale du MSIX

- [ ] Compléter le manifeste avec l'identité Publisher/Package réservée dans Partner Center.
- [ ] Préparer les logos et ressources du package.
- [ ] Construire le MSIX avec les outils Windows SDK (`MakeAppx.exe`).
- [ ] Prévoir une signature auto-signée uniquement pour le test local.

### Phase 2 — validation Windows

- [ ] Vérifier premier lancement, association temporaire, jeton HTTPS, WebSocket et réception d'une mission.
- [ ] Vérifier le lancement d'OpenCode comme processus enfant.
- [ ] Vérifier la conservation des données et des clés après mise à jour.
- [ ] Vérifier démarrage automatique, désactivation par l'utilisateur, arrêt et désinstallation.
- [ ] Exécuter Windows App Certification Kit et tester avec les antivirus tiers.

### Phase 3 — Microsoft Store

- [ ] Terminer la vérification du compte Entreprise.
- [ ] Soumettre le MSIX et fournir les éléments de test à Microsoft.
- [ ] Laisser le Store signer le package accepté, puis distribuer uniquement la version publiée par le Store.

## Séparation des chantiers

Ce chantier change le mode de distribution. Il ne corrige pas, à lui seul, le problème de connexion WebSocket qui provoque actuellement la progression figée dans Oria Code. Le correctif de diagnostic du Runtime reste un chantier distinct.
