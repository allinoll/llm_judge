"""Fixed Bank of Russia rate for comparable project reports."""

RUB_PER_USD = 82.7937
RATE_NOTE = f"Курс Банка России на 12.12.2026 — {str(RUB_PER_USD).replace('.', ',')} ₽ за доллар."


def rubles(usd: float) -> float:
    return usd * RUB_PER_USD
