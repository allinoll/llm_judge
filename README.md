# llm_judge · КТ-3

GPT‑6 Luna через OpenAI сравнивает ответы поддержки Ozon. Из 150 пар 135 оцениваем по `consensus.winner`, 15 пропускаем до обращения к модели. Два диагностических примера считаем отдельно. [Дизайн-док](design_doc_template-4.md) · [ADR](ADR-001.md) · [Eval set](eval.jsonl)

## Проверка без ключа

Linux или macOS, Python 3.12. После установки зависимостей обе проверки работают без сети.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python kt3.py
python -m judging.experiments
```

Первая команда после установки запускает семь сценариев с имитацией HTTP и S3. Затем [тест архива](tests/test_archive.py) разбирает реальные ответы OpenAI, проверяет решения и побайтно сверяет девять отчётов во временной папке. [Протокол](runs/kt3-openai-luna-800/scenarios.log). Вторая команда пересчитывает эффект арбитража, повторов и интервалы разностей. Полный набор тестов — `python -m unittest discover -s tests -v`. При первом запуске tiktoken может скачать словарь.

## Результаты

| Цикл | Baseline | Судья | Покрытие | κ | Журнал судьи |
|---|---:|---:|---:|---:|---|
| [Control](runs/kt3-openai-luna-800/README.md) | 69/135 | 84/135 | 110/135 | 0,6358 | [JSONL](runs/kt3-openai-luna-800/rubric/attempts.jsonl) |
| [Calibrated](runs/luna-calibrated-05/rubric/report.md) | 72/135 | 82/135 | 116/135 | 0,5469 | [JSONL](runs/luna-calibrated-05/rubric/attempts.jsonl) |
| [Retry](runs/luna-retry-03/rubric/report.md) | 75/135 | 83/135 | 113/135 | 0,5891 | [JSONL](runs/luna-retry-03/rubric/attempts.jsonl) |

Все три цикла завершены. Судья не прошёл пороги качества. [Сравнение и ограничения](design_doc_template-4.md#63-сравнение-экспериментов) · [Ответы на вопросы](design_doc_template-4.md#10-ответы-на-открытые-вопросы)

В каждом каталоге [runs](runs/) есть baseline, diagnostics и rubric. Внутри этапа хранятся параметры и эталоны в `manifest.json`, входные бюджеты в `input_tokens.json`, исходные ответы и расходы в `attempts.jsonl`, решения в `results.jsonl`, метрики в `report.md` и статус в `outcome.json`. Во время нового запуска журнал пишется по одной паре в `attempts/` для возобновления после сбоя.

## Что проверять в репозитории

| Компонент | Реализация |
|---|---|
| Общий CLI и управление попытками | [harness.py](harness.py), [runner.py](judging/runner.py), [API](judging/api.py), [чекпоинты](judging/storage.py) |
| Оценка | [Baseline](judging/baseline/judge.py), [судья и арбитраж](judging/rubric/judge.py), [промпты](prompts/), [правила](rules/ozon-ru-v0.3.json) |
| Метрики | [Accuracy, κ и bootstrap](judging/metrics.py), [swap, safety и критерии](judging/rubric/report.py), [расходы, задержки и отчёт](judging/report.py) |
| Сценарии | [Исполняемые проверки](tests/test_harness.py), [ожидания и результаты](design_doc_template-4.md#55-контрольный-запуск-кт3-и-многошаговые-сценарии) |
| Архитектура | [Design Doc](design_doc_template-4.md), [ADR-001](ADR-001.md) |

## Платный запуск

Выберите одну команду для нового цикла. [run_luna.py](run_luna.py) читает `OPENAI_API_KEY` или запрашивает ключ скрытым вводом. Профиль по умолчанию — control. У всех профилей вход до 3 000 токенов и выход до 800 с учётом рассуждений.

```bash
python run_luna.py runs/new-control
python run_luna.py runs/new-calibrated --profile calibrated --rules rules/ozon-ru-v0.5.json
python run_luna.py runs/new-retry --profile retry
```

Для возобновления добавьте `--resume` к той же команде. Дедлайн каждого этапа — 900 с от начала батча. После истечения используйте новый каталог. Для ручного запуска отдельных этапов через общий CLI контрольный цикл выглядит так.

```bash
run_dir=runs/another-control
python -m harness run --judge baseline --out "$run_dir/baseline" &&
python -m harness run --judge rubric --profile control --diagnostics --out "$run_dir/diagnostics" &&
python -m harness run --judge rubric --profile control --out "$run_dir/rubric" \
  --baseline-run "$run_dir/baseline" --diagnostics-run "$run_dir/diagnostics"
```

Коды выхода — 0 для complete/pass, 1 для complete/fail, 2 при ошибке конфигурации, 3 для incomplete, 4 для complete/pending. Код 1 полного судьи означает сохранённый замер с нарушенными порогами. Сравнение требует завершённого baseline с покрытием от 95 % и теми же API, моделью, набором и эталоном. Диагностика проверяет победителя B в обоих порядках и C3 у A в №152. Различие первичных баллов само по себе не отменяет успешную проверку этих условий.

`python -m harness report --run "$run_dir/rubric"` перезаписывает отчёт из журнала без API. Для ручной проверки добавьте `--review review.json`. Возьмите `queue_sha256` из `review_queue.json`. В `answers` укажите id, side, булевы grounded и invented_source, при comment_required заполните comment. В justifications укажите id, stage, булевы neutral и emoji. Ревью не меняет прогнозы модели.

## CI и S3

На PR выполняются тесты без ключей API и S3. Платный прогон запускайте вручную через Actions → Judge evaluation → Run workflow на проверенной версии кода. Секреты доступны только шагу оценки.

[Workflow](.github/workflows/judge.yml) использует секреты OPENAI_API_KEY, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY и при необходимости AWS_SESSION_TOKEN. Настройте AWS_REGION и HARNESS_S3_PREFIX. При наличии HARNESS_BASELINE_S3 используется готовый ориентир, иначе CI измеряет baseline. HARNESS_REFERENCE_S3 задаёт предыдущую принятую конфигурацию. Для продолжения задайте resume_prefix из CI summary. Используйте приватный бакет с условными записями If-Match и If-None-Match и сроком хранения 30 дней. Альтернативный endpoint задаётся через HARNESS_S3_ENDPOINT_URL. Локальный запуск не требует S3.
