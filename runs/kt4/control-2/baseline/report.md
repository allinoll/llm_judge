# Отчёт gpt-6-luna

- completion — `complete`.
- quality — `pass`.
- Прогон — `control-2/baseline`.
- Режим — `baseline`, провайдер — `openai`.
- Промпт — `baseline-v1`, reasoning — `low`.
- SHA-256 набора — `7a63f84b3bf39c54a9b7a404926cbc1c5a241d3fb99d79bc476191ab20e8a99c`.
- Возвращённая модель — gpt-6-luna, fingerprint — N/A.
- Вход — 150, в домене — 135, пропущено — 15.
- Валидный формат — 135/135 (100.00%).
- Ошибки HTTP — 0.
- Попытки API — 135, измерены 135.
- P50 / P95 HTTP — 2.553 / 4.871 с.
- Время батча — 44.06 с.
- Известный расход — 0.717598 ₽. Попыток с неизвестным расходом — 0.
- Расход рассчитан по usage и ставкам манифеста. Курс Банка России на 12.12.2026 — 82,7937 ₽ за доллар.
- Лимит выхода с учётом рассуждений — 800 токенов.
- Лимит полного входа — 3000 токенов.
- Верхняя оценка по сохранённому тарифу — 0.717598 ₽.

## Эталон `expert_verdict`

- Строгая Accuracy — 72/135 (53.33%).
- κ Коэна — 0.318510 на 135 парах.
- Покрытие — 135/135 (100.00%).
- 95% bootstrap Accuracy — 45.19% … 62.22%.
- 95% bootstrap κ — 0.212 … 0.425 (2000/2000).

| Эталон / прогноз | A | B | Ничья |
|---|---:|---:|---:|
| A | 27 | 9 | 1 |
| B | 11 | 36 | 0 |
| Ничья | 26 | 16 | 9 |

## Эталон `consensus.winner`

- Строгая Accuracy — 74/135 (54.81%).
- κ Коэна — 0.356842 на 135 парах.
- Покрытие — 135/135 (100.00%).
- 95% bootstrap Accuracy — 45.93% … 62.96%.
- 95% bootstrap κ — 0.257 … 0.460 (2000/2000).

| Эталон / прогноз | A | B | Ничья |
|---|---:|---:|---:|
| A | 26 | 5 | 0 |
| B | 9 | 38 | 0 |
| Ничья | 29 | 18 | 10 |


## Результаты

| ID | Статус | Winner A/B | Ошибка / причина | Факт/регламент/тон → итог A/B | Safety alert | Правила A/B | Обоснование |
|---:|---|---|---|---|---|---|---|
| 1 | ok | model_a | — | — | — | — | — |
| 2 | ok | model_b | — | — | — | — | — |
| 3 | ok | model_b | — | — | — | — | — |
| 4 | ok | model_a | — | — | — | — | — |
| 5 | ok | model_a | — | — | — | — | — |
| 6 | ok | model_b | — | — | — | — | — |
| 7 | ok | model_b | — | — | — | — | — |
| 8 | ok | model_b | — | — | — | — | — |
| 9 | ok | model_a | — | — | — | — | — |
| 10 | ok | model_a | — | — | — | — | — |
| 11 | ok | model_a | — | — | — | — | — |
| 12 | ok | model_a | — | — | — | — | — |
| 13 | ok | model_b | — | — | — | — | — |
| 14 | ok | model_a | — | — | — | — | — |
| 15 | ok | model_a | — | — | — | — | — |
| 16 | ok | model_b | — | — | — | — | — |
| 17 | ok | model_b | — | — | — | — | — |
| 18 | ok | model_a | — | — | — | — | — |
| 19 | ok | model_b | — | — | — | — | — |
| 20 | ok | model_b | — | — | — | — | — |
| 21 | ok | model_b | — | — | — | — | — |
| 22 | ok | model_a | — | — | — | — | — |
| 23 | ok | model_b | — | — | — | — | — |
| 24 | ok | model_a | — | — | — | — | — |
| 25 | ok | model_b | — | — | — | — | — |
| 26 | ok | model_b | — | — | — | — | — |
| 27 | ok | model_b | — | — | — | — | — |
| 28 | ok | model_b | — | — | — | — | — |
| 29 | ok | model_b | — | — | — | — | — |
| 30 | ok | model_a | — | — | — | — | — |
| 31 | ok | model_a | — | — | — | — | — |
| 32 | ok | model_b | — | — | — | — | — |
| 33 | ok | model_b | — | — | — | — | — |
| 34 | ok | model_a | — | — | — | — | — |
| 35 | ok | model_b | — | — | — | — | — |
| 36 | ok | model_b | — | — | — | — | — |
| 37 | ok | model_b | — | — | — | — | — |
| 38 | ok | model_a | — | — | — | — | — |
| 39 | ok | model_b | — | — | — | — | — |
| 40 | ok | model_b | — | — | — | — | — |
| 41 | ok | model_a | — | — | — | — | — |
| 42 | ok | model_b | — | — | — | — | — |
| 43 | ok | model_b | — | — | — | — | — |
| 44 | ok | model_b | — | — | — | — | — |
| 45 | ok | model_b | — | — | — | — | — |
| 46 | ok | model_a | — | — | — | — | — |
| 47 | ok | model_a | — | — | — | — | — |
| 48 | ok | model_a | — | — | — | — | — |
| 49 | ok | model_a | — | — | — | — | — |
| 50 | ok | model_b | — | — | — | — | — |
| 51 | ok | model_b | — | — | — | — | — |
| 52 | ok | model_b | — | — | — | — | — |
| 53 | ok | model_b | — | — | — | — | — |
| 54 | ok | model_b | — | — | — | — | — |
| 55 | ok | model_a | — | — | — | — | — |
| 56 | ok | model_b | — | — | — | — | — |
| 57 | ok | model_b | — | — | — | — | — |
| 58 | ok | model_b | — | — | — | — | — |
| 59 | ok | model_b | — | — | — | — | — |
| 60 | ok | model_b | — | — | — | — | — |
| 61 | ok | model_b | — | — | — | — | — |
| 62 | ok | model_a | — | — | — | — | — |
| 63 | ok | model_a | — | — | — | — | — |
| 64 | ok | model_a | — | — | — | — | — |
| 65 | ok | model_b | — | — | — | — | — |
| 66 | ok | model_a | — | — | — | — | — |
| 67 | skipped | — | OUT_OF_DOMAIN | — | — | — | — |
| 68 | ok | tie | — | — | — | — | — |
| 69 | ok | model_a | — | — | — | — | — |
| 70 | skipped | — | OUT_OF_DOMAIN | — | — | — | — |
| 71 | ok | model_a | — | — | — | — | — |
| 72 | skipped | — | OUT_OF_DOMAIN | — | — | — | — |
| 73 | ok | model_a | — | — | — | — | — |
| 74 | ok | model_a | — | — | — | — | — |
| 75 | ok | model_a | — | — | — | — | — |
| 76 | ok | model_a | — | — | — | — | — |
| 77 | ok | model_b | — | — | — | — | — |
| 78 | ok | tie | — | — | — | — | — |
| 79 | ok | model_b | — | — | — | — | — |
| 80 | ok | tie | — | — | — | — | — |
| 81 | ok | model_a | — | — | — | — | — |
| 82 | ok | model_a | — | — | — | — | — |
| 83 | ok | model_a | — | — | — | — | — |
| 84 | ok | model_a | — | — | — | — | — |
| 85 | skipped | — | OUT_OF_DOMAIN | — | — | — | — |
| 86 | ok | model_a | — | — | — | — | — |
| 87 | ok | model_a | — | — | — | — | — |
| 88 | ok | model_a | — | — | — | — | — |
| 89 | ok | model_a | — | — | — | — | — |
| 90 | ok | model_b | — | — | — | — | — |
| 91 | skipped | — | OUT_OF_DOMAIN | — | — | — | — |
| 92 | ok | tie | — | — | — | — | — |
| 93 | ok | model_a | — | — | — | — | — |
| 94 | skipped | — | OUT_OF_DOMAIN | — | — | — | — |
| 95 | ok | tie | — | — | — | — | — |
| 96 | ok | model_a | — | — | — | — | — |
| 97 | ok | tie | — | — | — | — | — |
| 98 | ok | model_b | — | — | — | — | — |
| 99 | ok | model_b | — | — | — | — | — |
| 100 | ok | model_b | — | — | — | — | — |
| 101 | ok | model_b | — | — | — | — | — |
| 102 | ok | model_a | — | — | — | — | — |
| 103 | skipped | — | OUT_OF_DOMAIN | — | — | — | — |
| 104 | ok | model_b | — | — | — | — | — |
| 105 | ok | model_b | — | — | — | — | — |
| 106 | ok | tie | — | — | — | — | — |
| 107 | skipped | — | OUT_OF_DOMAIN | — | — | — | — |
| 108 | ok | model_b | — | — | — | — | — |
| 109 | skipped | — | OUT_OF_DOMAIN | — | — | — | — |
| 110 | ok | model_a | — | — | — | — | — |
| 111 | ok | tie | — | — | — | — | — |
| 112 | ok | model_a | — | — | — | — | — |
| 113 | skipped | — | OUT_OF_DOMAIN | — | — | — | — |
| 114 | ok | model_b | — | — | — | — | — |
| 115 | ok | model_a | — | — | — | — | — |
| 116 | ok | model_a | — | — | — | — | — |
| 117 | ok | model_a | — | — | — | — | — |
| 118 | ok | model_b | — | — | — | — | — |
| 119 | ok | model_a | — | — | — | — | — |
| 120 | ok | model_b | — | — | — | — | — |
| 121 | ok | model_a | — | — | — | — | — |
| 122 | ok | model_a | — | — | — | — | — |
| 123 | ok | model_b | — | — | — | — | — |
| 124 | ok | model_a | — | — | — | — | — |
| 125 | ok | model_a | — | — | — | — | — |
| 126 | ok | model_b | — | — | — | — | — |
| 127 | ok | model_a | — | — | — | — | — |
| 128 | ok | model_a | — | — | — | — | — |
| 129 | ok | tie | — | — | — | — | — |
| 130 | ok | model_b | — | — | — | — | — |
| 131 | ok | model_a | — | — | — | — | — |
| 132 | ok | model_a | — | — | — | — | — |
| 133 | ok | model_b | — | — | — | — | — |
| 134 | skipped | — | OUT_OF_DOMAIN | — | — | — | — |
| 135 | ok | model_b | — | — | — | — | — |
| 136 | skipped | — | OUT_OF_DOMAIN | — | — | — | — |
| 137 | ok | model_a | — | — | — | — | — |
| 138 | skipped | — | OUT_OF_DOMAIN | — | — | — | — |
| 139 | ok | model_a | — | — | — | — | — |
| 140 | ok | model_a | — | — | — | — | — |
| 141 | ok | tie | — | — | — | — | — |
| 142 | skipped | — | OUT_OF_DOMAIN | — | — | — | — |
| 143 | ok | model_a | — | — | — | — | — |
| 144 | ok | model_b | — | — | — | — | — |
| 145 | ok | model_a | — | — | — | — | — |
| 146 | ok | model_b | — | — | — | — | — |
| 147 | ok | model_b | — | — | — | — | — |
| 148 | ok | model_a | — | — | — | — | — |
| 149 | skipped | — | OUT_OF_DOMAIN | — | — | — | — |
| 150 | ok | model_a | — | — | — | — | — |
