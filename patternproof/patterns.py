"""The 13 patterns in the Dark Patterns Guidelines 2023, plus one extra key."""

PATTERNS = {
    "false_urgency": (1, "False urgency"),
    "basket_sneaking": (2, "Basket sneaking"),
    "confirm_shaming": (3, "Confirm shaming"),
    "forced_action": (4, "Forced action"),
    "subscription_trap": (5, "Subscription trap"),
    "interface_interference": (6, "Interface interference"),
    "bait_and_switch": (7, "Bait and switch"),
    "drip_pricing": (8, "Drip pricing"),
    "disguised_advertisement": (9, "Disguised advertisement"),
    "nagging": (10, "Nagging"),
    "trick_question": (11, "Trick question"),
    "saas_billing": (12, "SaaS billing"),
    "rogue_malware": (13, "Rogue malware"),
    # Not one of the 13 by name; recorded as an observation for the reviewer (DPDP consent and interface interference).
    "preticked_consent": (None, "Pre-ticked consent"),
}

GUIDELINE_PATTERNS = tuple(k for k, (no, _) in PATTERNS.items() if no)

SEVERITIES = ("Critical", "Major", "Minor")


def pattern_name(key: str) -> str:
    return PATTERNS.get(key, (None, key))[1]


def pattern_ref(key: str) -> str:
    no = PATTERNS.get(key, (None, key))[0]
    return f"Guidelines 2023, pattern {no}" if no else "Reviewer to map (DPDP consent / interface interference)"
