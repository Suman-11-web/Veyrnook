# Frozen plan catalog installed by the initial data migration.
INITIAL_PLANS = (
    {
        "name": "Free",
        "tier_label": "STARTER",
        "description": "A free starting point for solo sellers and new shops.",
        "price_paise": 0,
        "product_limit": 25,
        "is_featured": False,
        "features": "Up to 25 active products\nSeller product and inventory management\nOrder and expense tracking\nMarketplace listings after owner approval",
    },
    {
        "name": "Business",
        "tier_label": "GROWING STORE",
        "description": "More room for growing retail shops and active merchants.",
        "price_paise": 29900,
        "product_limit": 100000,
        "is_featured": True,
        "features": "Unlimited active products\nInventory, orders, and expense tracking\nCustomer and sales reports\nSeller business insights",
    },
    {
        "name": "Pro",
        "tier_label": "SCALE & ENTERPRISE",
        "description": "The same full seller workspace at the highest catalogue tier.",
        "price_paise": 69900,
        "product_limit": 100000,
        "is_featured": False,
        "features": "Everything available in Business\nUnlimited active products\nSeller reports and business insights\nManual UPI plan payment with owner verification",
    },
)
