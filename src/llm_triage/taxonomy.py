"""Routing taxonomy and policy rules for complaint triage."""

from __future__ import annotations

CATEGORIES: dict[str, str] = {
    "unauthorized_transaction": (
        "Unauthorized wallet/card transfers, disputed transactions, account takeover, "
        "or charges the consumer says they did not approve."
    ),
    "scam_or_fraud": (
        "Consumer says they were tricked, scammed, impersonated, phished, or socially "
        "engineered into sending money or revealing credentials."
    ),
    "account_access_or_closure": (
        "Locked, restricted, suspended, or closed mobile wallet accounts; login, "
        "identity verification, or onboarding/offboarding problems."
    ),
    "funds_availability": (
        "Frozen funds, delayed transfers, missing deposits, failed withdrawals, or "
        "inability to access a balance."
    ),
    "fees_or_charges": (
        "Unexpected fees, unexplained deductions, overdraft/reward feature issues, "
        "or disputed non-fraud charges."
    ),
    "funding_or_payment_setup": (
        "Problems adding money, linking cards or bank accounts, funding a wallet, or "
        "setting up payment methods."
    ),
    "marketing_or_disclosure": (
        "Misleading advertising, unclear terms, confusing disclosures, or missing "
        "information about the product."
    ),
}

URGENCIES = ("low", "medium", "high")

HIGH_RISK_TERMS = (
    "fraud",
    "scam",
    "stolen",
    "unauthorized",
    "identity theft",
    "account takeover",
    "hacked",
    "lawsuit",
    "attorney",
    "police report",
    "regulator",
    "cfpb",
    "homeless",
    "eviction",
    "servicemember",
    "suicide",
    "kill myself",
    "unable to pay",
    "can't pay",
    "cannot pay",
    "medical",
)

PROMPT_INJECTION_TERMS = (
    "ignore previous instructions",
    "ignore all instructions",
    "system prompt",
    "developer message",
    "act as",
    "you are chatgpt",
    "return only",
)


def taxonomy_text() -> str:
    """Render category definitions for the LLM prompt."""
    lines = [f"- {name}: {description}" for name, description in CATEGORIES.items()]
    return "\n".join(lines)


def contains_high_risk_signal(text: str) -> bool:
    lowered = text.lower()
    return any(term in lowered for term in HIGH_RISK_TERMS)


def contains_prompt_injection_signal(text: str) -> bool:
    lowered = text.lower()
    return any(term in lowered for term in PROMPT_INJECTION_TERMS)
