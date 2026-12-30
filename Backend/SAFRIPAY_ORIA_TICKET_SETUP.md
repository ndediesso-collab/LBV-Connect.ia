# SAFRIPAY Checkout — ORIA TICKET

This integration uses the hosted Checkout Payin API. The buyer is redirected to SAFRIPAY, chooses Airtel Gabon or Moov Money Gabon, and confirms payment on the provider page.

## Backend environment

Set these variables on the Render backend service (never in GitHub or the browser):

- \`TICKETING_PAYMENT_ADAPTER=safripay_checkout\`
- \`SAFRIPAY_CHECKOUT_API_KEY\` — Checkout Payin API key
- \`SAFRIPAY_CHECKOUT_API_SECRET\` — Checkout Payin API secret
- \`SAFRIPAY_WEBHOOK_SECRET\` — webhook signing secret from SAFRIPAY settings
- \`SAFRIPAY_REDIRECT_URL\` — optional HTTPS return URL on the domain registered in SAFRIPAY settings. The literal \`{slug}\` token is replaced by the event slug.

Optional:
- \`SAFRIPAY_API_BASE_URL=https://safripay.me/api/v1\`

Do not configure Payin Direct credentials as Checkout credentials. SAFRIPAY issues separate keys for Payin Direct, Checkout and Payout.

## Webhook

Register this URL in SAFRIPAY settings:

\`https://lbv-connect-api.onrender.com/public/commerce/webhooks/safripay\`

The backend validates \`X-Signature\` using HMAC-SHA256 over \`timestamp + "." + raw request body\`, with a five-minute timestamp tolerance. After receiving a notification, it also retrieves the Checkout order through the authenticated server API and checks that the provider reports \`paid\`, the amount matches the ORIA ticket order, and the currency is XAF. Only then does it validate the order and issue tickets.

Do not treat the browser redirect query string as proof of payment.

## Database

Apply \`oria_commerce_ticketing_safripay_c25.sql\` after the core ticketing schema and wallet/ledger migrations (C3, C21 and C22). C25 is additive and keeps existing MarzPay records compatible.

## Fee accounting

SAFRIPAY's public Checkout documentation says fees vary by country/operator and are deducted from the provider balance. Its published order-status example does not define a fee field. Therefore this integration does not hardcode a fee percentage or claim that a 3.5% surcharge is collected from the buyer. Verify the exact checkout fee presentation and settlement in a low-value controlled test, then add explicit provider-fee reconciliation if the API exposes the amount.

The ORIA commission remains calculated by the existing ticket ledger at 250 XAF per paid ticket.

## Payout

Payout is not enabled by this Checkout adapter. SAFRIPAY states that KYC is required for transfers and Payout API access. Keep payout disabled until SAFRIPAY approves the account and its Payout API contract is separately verified.
