# Oria Runtime — distribution MSIX Microsoft Store

**État : fondation de build ajoutée, première génération locale à exécuter sur Windows. Ce n'est pas encore un package certifié ni publiable.**

L'objectif est de distribuer Oria Runtime comme application de bureau Win32 empaquetée en MSIX via Microsoft Store. Le Store est le canal d'installation, de signature de distribution et de mise à jour ; il ne devient pas un intermédiaire dans l'exécution des missions.

## Architecture conservée

- Oria Code reste l'interface web.
- Le Backend Oria sur Render reste responsable des utilisateurs, des appareils, des jetons et des missions.
- Supabase conserve les données et les événements.
- Oria Runtime s'exécute sur le PC Windows et communique avec le Backend en HTTPS et WebSocket.
- OpenCode reste un processus local lancé et contrôlé par Oria Runtime.

Les données modifiables ne sont jamais écrites dans le dossier d'installation MSIX, qui est en lecture seule. La configuration, les clés DPAPI, l'empreinte du serveur, SQLite, les journaux et les projets restent dans `%LOCALAPPDATA%\Oria\Runtime`.

## Ce qui vient d'être ajouté sur cette branche

- `Runtime/oria_runtime/packaged_entry.py` : point d'entrée de production pour le MSIX. Il accepte `--self-test`, `--enrollment-token-file`, les commandes `enroll/run/status` et le démarrage sans argument.
- Au premier démarrage sans association existante, une boîte de dialogue Windows demande le code temporaire Oria avec saisie masquée.
- `Runtime/runtime-defaults.json` : valeurs de package non secrètes, dont l'URL HTTPS du Backend et la version attendue d'OpenCode.
- `Runtime/requirements-build.txt` : version de PyInstaller fixée pour reproduire le build.
- `Runtime/oria_runtime_launcher.py` : point d'entrée PyInstaller.
- `Runtime/licenses/OPENCODE-LICENSE.txt` : texte MIT d'OpenCode à redistribuer avec le binaire.
- `Oria_Runtime_MSIX_BuildKit/build/Build-OriaRuntimeMsix.ps1` : construit le Runtime, assemble le dossier MSIX et appelle MakeAppx.
- `Runtime/oria_runtime/config.py` : expansion des variables d'environnement dans les chemins Windows.

## Pré-requis de génération

Exécuter le build depuis Windows x64, dans le dépôt sur cette branche, avec :

1. Python 3.10 à 3.15.
2. Windows 10/11 SDK contenant `MakeAppx.exe`.
3. Un accès Internet pour installer les dépendances Python dans un environnement de build temporaire.
4. Le binaire OpenCode Windows x64 correspondant à la version déclarée dans `Runtime/runtime-defaults.json` (actuellement 2.5.1). Par défaut, le script le recherche dans l'installation locale Oria Runtime.

Le build utilise un environnement Python temporaire et ne remplace pas le venv Runtime existant. Les résultats intermédiaires sont supprimés à la fin. Le MSIX généré est conservé dans `Oria_Runtime_MSIX_BuildKit/out/`, dossier ignoré par Git.

## Générer le MSIX après réservation de l'identité Store

Dans Partner Center, créer l'application et réserver son nom. Relever les valeurs exactes d'identité attribuées par Microsoft : **Package/Identity/Name** et **Publisher**. Ne pas inventer ces deux valeurs et ne pas utiliser une identité de test lors de la soumission.

Exemple PowerShell (remplacer les valeurs par celles affichées dans Partner Center) :

```powershell
$repo = Join-Path $env:USERPROFILE "Desktop\LBV-Connect.ia"
$build = Join-Path $repo "Oria_Runtime_MSIX_BuildKit\build\Build-OriaRuntimeMsix.ps1"

& $build `
  -PackageIdentityName "IDENTITE_EXACTE_PARTNER_CENTER" `
  -PackagePublisher "CN=EDITEUR_EXACT_PARTNER_CENTER" `
  -PublisherDisplayName "Oria" `
  -Version "0.3.0.0"
```

Le script :
- crée un environnement de build temporaire ;
- installe les dépendances Runtime et PyInstaller ;
- compile le lanceur en dossier `OriaRuntime.exe + _internal` ;
- place `opencode.exe` dans `tools\engine` ;
- ajoute les paramètres de Runtime et les notices de licence ;
- génère les images de manifeste temporaires avec un symbole circulaire noir et blanc ;
- remplace les quatre champs d'identité du manifeste ;
- produit un MSIX x64 non signé et imprime sa taille et son empreinte SHA-256.

Les images générées sont des placeholders de build. Elles devront être remplacées par les véritables ressources de marque Oria avant la publication publique.

## Signature : voie Microsoft Store uniquement

Le script ne signe pas le package et ne crée aucun certificat. C'est volontaire : un MSIX soumis à Microsoft Store peut être envoyé sans certificat d'autorité de certification. Après certification, Microsoft Store applique sa propre signature au package. Un MSIX non signé ne doit pas être distribué directement ni utilisé comme installateur client. Pour la distribution hors Store, un certificat approuvé serait nécessaire.

La signature Store améliore la confiance d'installation et l'intégrité du package. Elle ne garantit pas qu'un antivirus tiers ne signalera jamais un binaire embarqué.

## Identité, données et mise à jour

- `Package/Identity/Name` et `Publisher` doivent correspondre exactement à l'application réservée dans Partner Center.
- Le manifeste déclare `runFullTrust`, nécessaire au Runtime de bureau et au lancement d'OpenCode comme processus local. Cette capacité restreinte doit être justifiée à Microsoft.
- Le démarrage automatique est désactivé par défaut dans le manifeste. Le contrôle de démarrage doit rester sous le contrôle de l'utilisateur.
- Les données du Runtime restent hors du package dans `%LOCALAPPDATA%\Oria\Runtime`, afin de préserver les clés et projets lors des mises à jour.

## Éléments restant à valider avant soumission

- Exécuter le premier build sur Windows et corriger les erreurs de packaging réelles.
- Installer une version signée via un canal de test pris en charge, puis valider association, jeton HTTPS, WebSocket, réception d'une mission et lancement d'OpenCode.
- Ajouter une expérience utilisateur claire pour afficher l'état du Runtime, l'arrêter et ouvrir l'aide / la politique de confidentialité. La boîte de dialogue d'association n'est qu'un premier parcours de démarrage.
- Remplacer les icônes placeholders par les assets officiels Oria.
- Vérifier le contenu des licences de toutes les dépendances réellement embarquées et joindre les notices requises.
- Exécuter Windows App Certification Kit et tester avec les antivirus tiers.
- Vérifier l'éligibilité et les preuves demandées pour un compte développeur Entreprise depuis le Gabon.
- Fournir notes de certification justifiant `runFullTrust`, support, politique de confidentialité, description et captures Store.
- Soumettre le MSIX à Partner Center et attendre la certification avant diffusion.

## Limites connues

- Le build script n'a pas encore été exécuté dans un environnement Windows de cette session. La génération MSIX reste donc à valider sur le PC de développement.
- La source initiale de l'ancien binaire publié par payload n'est pas retrouvée dans le dépôt. Le nouveau build reconstruit désormais l'exécutable à partir du code versionné et d'un contrat d'entrée dédié ; il faudra comparer son comportement à l'ancien Runtime lors des essais.
- Ce chantier change le mode de distribution. Il ne corrige pas, à lui seul, les coupures WebSocket observées sur le Runtime actuel. Le correctif Backend / Runtime reste indépendant.
- Aucun changement n'est apporté à `main`, aux variables Render ou au déploiement Vercel par ce chantier.
