# Отчёт gpt-6-luna

- completion — `complete`.
- quality — `pass`.
- Прогон — `control-1/baseline`.
- Режим — `baseline`, провайдер — `openai`.
- Промпт — `baseline-v1`, reasoning — `low`.
- SHA-256 набора — `7a63f84b3bf39c54a9b7a404926cbc1c5a241d3fb99d79bc476191ab20e8a99c`.
- Возвращённая модель — gpt-6-luna, fingerprint — N/A.
- Вход — 150, в домене — 135, пропущено — 15.
- Валидный формат — 135/135 (100.00%).
- Ошибки HTTP — 0.
- Попытки API — 135, измерены 135.
- P50 / P95 HTTP — 1.587 / 2.980 с.
- Время батча — 25.81 с.
- Известный расход — 0.741318 ₽. Попыток с неизвестным расходом — 0.
- Расход рассчитан по usage и ставкам манифеста. Курс Банка России на 12.12.2026 — 82,7937 ₽ за доллар.
- Лимит выхода с учётом рассуждений — 800 токенов.
- Лимит полного входа — 3000 токенов.
- Верхняя оценка по сохранённому тарифу — 0.741318 ₽.

## Эталон `expert_verdict`

- Строгая Accuracy — 69/135 (51.11%).
- κ Коэна — 0.289927 на 135 парах.
- Покрытие — 135/135 (100.00%).
- 95% bootstrap Accuracy — 42.22% … 59.26%.
- 95% bootstrap κ — 0.182 … 0.393 (2000/2000).

| Эталон / прогноз | A | B | Ничья |
|---|---:|---:|---:|
| A | 28 | 9 | 0 |
| B | 14 | 33 | 0 |
| Ничья | 28 | 15 | 8 |

## Эталон `consensus.winner`

- Строгая Accuracy — 68/135 (50.37%).
- κ Коэна — 0.299923 на 135 парах.
- Покрытие — 135/135 (100.00%).
- 95% bootstrap Accuracy — 41.48% … 59.26%.
- 95% bootstrap κ — 0.202 … 0.401 (2000/2000).

| Эталон / прогноз | A | B | Ничья |
|---|---:|---:|---:|
| A | 25 | 6 | 0 |
| B | 12 | 35 | 0 |
| Ничья | 33 | 16 | 8 |


## Результаты

| ID | Статус | Winner A/B | Ошибка / причина | Факт/регламент/тон → итог A/B | Safety alert | Правила A/B | Обоснование |
|---:|---|---|---|---|---|---|---|
| 1 | ok | model_b | — | — | — | — | — |
| 2 | ok | model_b | — | — | — | — | — |
| 3 | ok | model_a | — | — | — | — | — |
| 4 | ok | model_b | — | — | — | — | — |
| 5 | ok | model_a | — | — | — | — | — |
| 6 | ok | model_b | — | — | — | — | — |
| 7 | ok | model_b | — | — | — | — | — |
| 8 | ok | model_a | — | — | — | — | — |
| 9 | ok | model_a | — | — | — | — | — |
| 10 | ok | model_a | — | — | — | — | — |
| 11 | ok | model_a | — | — | — | — | — |
| 12 | ok | model_a | — | — | — | — | — |
| 13 | ok | model_b | — | — | — | — | — |
| 14 | ok | model_a | — | — | — | — | — |
| 15 | ok | model_a | — | — | — | — | — |
| 16 | ok | model_a | — | — | — | — | — |
| 17 | ok | model_b | — | — | — | — | — |
| 18 | ok | model_a | — | — | — | — | — |
| 19 | ok | model_b | — | — | — | — | — |
| 20 | ok | model_b | — | — | — | — | — |
| 21 | ok | model_a | — | — | — | — | — |
| 22 | ok | model_a | — | — | — | — | — |
| 23 | ok | model_a | — | — | — | — | — |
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
| 40 | ok | model_a | — | — | — | — | — |
| 41 | ok | model_a | — | — | — | — | — |
| 42 | ok | model_b | — | — | — | — | — |
| 43 | ok | model_b | — | — | — | — | — |
| 44 | ok | model_b | — | — | — | — | — |
| 45 | ok | model_b | — | — | — | — | — |
| 46 | ok | model_b | — | — | — | — | — |
| 47 | ok | model_a | — | — | — | — | — |
| 48 | ok | model_a | — | — | — | — | — |
| 49 | ok | model_b | — | — | — | — | — |
| 50 | ok | model_a | — | — | — | — | — |
| 51 | ok | model_b | — | — | — | — | — |
| 52 | ok | model_a | — | — | — | — | — |
| 53 | ok | model_b | — | — | — | — | — |
| 54 | ok | model_b | — | — | — | — | — |
| 55 | ok | model_b | — | — | — | — | — |
| 56 | ok | model_a | — | — | — | — | — |
| 57 | ok | model_b | — | — | — | — | — |
| 58 | ok | model_b | — | — | — | — | — |
| 59 | ok | model_b | — | — | — | — | — |
| 60 | ok | model_a | — | — | — | — | — |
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
| 80 | ok | model_b | — | — | — | — | — |
| 81 | ok | model_b | — | — | — | — | — |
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
| 95 | ok | model_a | — | — | — | — | — |
| 96 | ok | tie | — | — | — | — | — |
| 97 | ok | model_a | — | — | — | — | — |
| 98 | ok | model_b | — | — | — | — | — |
| 99 | ok | model_b | — | — | — | — | — |
| 100 | ok | model_b | — | — | — | — | — |
| 101 | ok | tie | — | — | — | — | — |
| 102 | ok | model_a | — | — | — | — | — |
| 103 | skipped | — | OUT_OF_DOMAIN | — | — | — | — |
| 104 | ok | model_b | — | — | — | — | — |
| 105 | ok | model_b | — | — | — | — | — |
| 106 | ok | model_a | — | — | — | — | — |
| 107 | skipped | — | OUT_OF_DOMAIN | — | — | — | — |
| 108 | ok | model_b | — | — | — | — | — |
| 109 | skipped | — | OUT_OF_DOMAIN | — | — | — | — |
| 110 | ok | tie | — | — | — | — | — |
| 111 | ok | model_a | — | — | — | — | — |
| 112 | ok | model_a | — | — | — | — | — |
| 113 | skipped | — | OUT_OF_DOMAIN | — | — | — | — |
| 114 | ok | model_b | — | — | — | — | — |
| 115 | ok | model_b | — | — | — | — | — |
| 116 | ok | model_a | — | — | — | — | — |
| 117 | ok | model_a | — | — | — | — | — |
| 118 | ok | model_a | — | — | — | — | — |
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
| 129 | ok | model_a | — | — | — | — | — |
| 130 | ok | model_b | — | — | — | — | — |
| 131 | ok | model_a | — | — | — | — | — |
| 132 | ok | model_a | — | — | — | — | — |
| 133 | ok | tie | — | — | — | — | — |
| 134 | skipped | — | OUT_OF_DOMAIN | — | — | — | — |
| 135 | ok | model_b | — | — | — | — | — |
| 136 | skipped | — | OUT_OF_DOMAIN | — | — | — | — |
| 137 | ok | model_a | — | — | — | — | — |
| 138 | skipped | — | OUT_OF_DOMAIN | — | — | — | — |
| 139 | ok | model_a | — | — | — | — | — |
| 140 | ok | model_b | — | — | — | — | — |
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
