PRIMARY_PACKS = {
    "light_pack": {
        "price": 4000,
        "credits": 15000,
    },

    "intermediate_pack": {
        "price": 8000,
        "credits": 27000,
    },

    "pro_pack": {
        "price": 12000,
        "credits": 36000,
    },

    "business_pack": {
        "price": 45000,
        "credits": 120000,
    },

    # Pack Découverte permanent (35 jours). Prix 1500; attention à la RPC et Chariow.
    "discovery_pack": {
        "price": 1500,
        "credits": 7000,
    },
}


ADDON_PACKS = {
    "credits_1000_563": {
        "price": 600,
        "credits": 1000,
    },

    "credits_2000": {
        "price": 1000,
        "credits": 2000,
    },

    "credits_4000": {
        "price": 2000,
        "credits": 4000,
    },

    "credits_10000": {
        "price": 5000,
        "credits": 10000,
    },

    # Reserve aux utilisateurs du Pass Decouverte : achat unique.
    "discovery_topup_1000": {
        "price": 600,
        "credits": 1000,
    },
}
# ============================================================
# ORIA CODE — RECHARGES DU PORTEFEUILLE DÉDIÉ
# ============================================================
# Même séparation que le Chat : tarif et crédits ici, identifiants Chariow
# dans CHARIOW_CODE_PRODUCTS de app.services.payment_service.
# 40 % du prix est converti en valeur de crédits ; les 60 % restants
# correspondent à la part brute Oria (avant frais, taxes et coûts).
ORIA_CODE_ADDON_PACKS = {
    "decouverte": {"price": 2000, "credits": 8000},
    "builder": {"price": 5000, "credits": 20000},
    "pro": {"price": 10000, "credits": 40000},
    "studio": {"price": 20000, "credits": 80000},
    "business": {"price": 50000, "credits": 200000},
}
