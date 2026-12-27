# Recherche technique — eBilling et TicketUp

Recherche documentaire réalisée le 27 décembre 2026 à partir des pages publiques de TicketUp et de la documentation officielle eBilling. Aucun compte marchand ni accès API n'a été ouvert, et aucun paiement réel n'a été initié.

## Ce que TicketUp déclare utiliser

Les mentions légales de TicketUp indiquent que les paiements Airtel Money et Moov Money sont traités via eBilling. Sa politique de confidentialité décrit un parcours où la plateforme transmet les informations du payeur, le montant et une référence à eBilling, puis attend la confirmation du paiement avant de délivrer le billet.

Sources :
- https://ticket-up.store/mentions-legales
- https://ticket-up.store/politique-confidentialite

## API eBilling documentée

La documentation distingue l'API eBilling Merchant pour les encaissements (PAYIN) et l'API SHAP pour les décaissements (PAYOUT). Le frontend ne doit jamais appeler directement eBilling : les identifiants et les appels restent dans notre backend.

Flux PAYIN recommandé par la documentation :

1. Le backend récupère un jeton OAuth2 AWS Cognito avec le `client_id` et le `client_secret` du compte marchand. Le jeton est valable une heure et doit être mis en cache côté serveur.
2. Le backend crée une facture avec `POST /api/v1/merchant/e_bills` et conserve le `bill_id` ainsi qu'une référence interne unique.
3. Le backend déclenche l'USSD Push avec `POST /api/v2/merchant/e_bills/{bill_id}/ussd_push`, en indiquant le MSISDN du payeur et l'opérateur.
4. La réponse initiale `202 Accepted` / `PENDING` n'est qu'un accusé de réception : elle ne prouve pas l'encaissement.
5. Le backend attend le callback définitif de paiement (succès ou échec) et peut effectuer une enquête de statut pour réconcilier les cas incertains. Le billet ne doit être émis qu'après confirmation définitive.

Environnements :
- LAB / sandbox : `https://lab.billing-easy.net` pour l'API marchand ; portail de paiement de test et simulateur SIMU.
- Production : les URLs et les identifiants de production sont fournis dans le cadre de l'ouverture du compte marchand ; la documentation doit être revalidée avec le support avant bascule.

Authentification : l'ancien Basic Auth d'API n'est plus accepté. La documentation actuelle impose OAuth2/Cognito avec Bearer token.

## Décaissements et reversement des organisateurs

La documentation publique présente PAYOUT comme un flux distinct via SHAP, avec ses propres identifiants et mécanismes. Nous ne devons donc pas supposer que le paiement d'un billet peut être automatiquement partagé entre la plateforme et l'organisateur en un seul mouvement.

Avant de choisir le modèle de collecte, demander à Digitech Africa :
- Peut-on collecter sur le compte marchand de la plateforme puis reverser automatiquement la part nette à différents organisateurs ?
- Le modèle de sous-marchands ou de split settlement existe-t-il ?
- Quels documents KYC sont exigés pour la plateforme et pour chaque organisateur bénéficiaire ?
- Quels sont les frais par opérateur, les frais PAYOUT, les minimums, plafonds et délais de reversement ?
- Les remboursements peuvent-ils être déclenchés par API et comment sont traités les frais déjà prélevés ?
- Quelle est la procédure de validation et de production des callbacks PAYIN v2, leur signature et les scénarios de réconciliation ?

## Tarification — point non confirmé

Les pages publiques consultées parlent d'inscription gratuite et de frais réduits, mais ne publient pas de barème précis et opposable par transaction. Aucun taux eBilling fiable ne doit être intégré dans notre prévisionnel avant une proposition écrite ou un contrat marchand.

Contacts affichés par Digitech Africa :
- `support@digitech-africa.com`
- `contact@digitech-africa.com`
- `+241 74 80 80 00`

## Sources techniques

- Documentation export Markdown : https://ebilling-pay.com/llms.txt
- Espace développeur : https://ebilling-pay.com/developer
- Guide OAuth2/Cognito : https://ebilling-pay.com/developer/cognito
- Simulateur de paiement : https://ebilling-pay.com/developer/simu
- Portail marchand : https://ebilling-pay.com/
- Présentation des solutions Digitech Africa : https://www.digitech-africa.com/produits-et-services/

Cette note est une synthèse documentaire et non une confirmation contractuelle. Les tarifs, pays/opérateurs activés, reversements et conditions de compte doivent être validés directement auprès du prestataire.
## Précisions ajoutées après vérification de la documentation en ligne

- L'espace développeur confirme que l'authentification actuelle est Cognito OAuth2 / Bearer. Les dates de fin de Basic Auth sont passées : LAB depuis le 30 juin 2026 et Production depuis le 31 août 2026.
- Jeton LAB : `https://lab.billing-easy.net/oauth/token`. La documentation Cognito donne le jeton Production à `https://stg.billing-easy.com/oauth/token`. L'URL de base API Production doit être confirmée dans les informations de compte marchand avant mise en production.
- Un token est annoncé valable 3600 secondes. Il faut le mettre en cache côté serveur, demander uniquement les scopes activés sur le compte et ne jamais journaliser le token.
- Le guide SIMU confirme que la réponse `PENDING` après USSD Push est un accusé de réception et non un paiement final. Les scénarios réussite, échec, expiration, ambigu et introuvable doivent être réconciliés ; utiliser des références externes uniques à chaque tentative.
- Le site public d'eBilling présente des transferts PAYOUT en masse et des remboursements automatiques. Le guide Shap précise que les clés/callbacks API PAYOUT sont distincts des identifiants PAYIN Cognito. Cela prouve l'existence de capacités de décaissement groupé, mais pas un split settlement atomique au moment de la vente pour plusieurs organisateurs.
- Le guide Shap permet de suivre le montant et les frais par transaction ainsi que les soldes payin/payout. Il ne donne toujours pas de grille publique précise des frais appliqués à un marchand donné.

Sources complémentaires vérifiées le 27 décembre 2026 :
- https://ebilling-pay.com/developer/cognito
- https://ebilling-pay.com/developer/simu
- https://ebilling-pay.com/developer/shap
- https://ebilling-pay.com/