# llm_judge · КТ-4

GPT‑6 Luna через OpenAI сравнивает ответы поддержки Ozon. Из 150 пар 135 оцениваем по `consensus.winner`, 15 пропускаем до обращения к модели. Два диагностических примера считаем отдельно. [Дизайн-док](design_doc_template-4.md) · [ADR](ADR-001.md) · [Eval set](eval.jsonl)

## Демонстрация КТ-4 без ключа

Python 3.12, Linux/macOS, запуск из корня проекта. Для просмотра архива достаточно Streamlit. Установка зависимостей и первая загрузка образа требуют сети. [Выбор Phoenix](ADR-002.md) · [Разборы](design_doc_template-4.md#94-три-провала-control) · [Реальные трейсы](runs/kt4/control-1/rubric/spans.jsonl.gz) · [Реконструкции КТ-3](runs/reconstructed/).

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m streamlit run dashboard.py --server.address 127.0.0.1 --browser.gatherUsageStats false
```

Откройте [дашборд](http://127.0.0.1:8501). Выберите `kt4/control-1/rubric`, вкладку «Пары и трейсы» и №17, №38 или №4. Для сравнения с реконструкциями выберите `kt3-openai-luna-800/rubric` и №5, №3 или №12. В «Запусках» сравниваются полные батчи, остальные вкладки реагируют на фильтры. Для старых данных TTFT и E2E пары неизвестны. Для нового запуска без полного журнала спанов отсутствующие значения также остаются N/A.

В другом терминале с активным окружением выполните следующие команды.

```bash
run=runs/kt4/control-1/rubric
python -m harness replay --run "$run" --case-id 17
python -m judging.experiments --repeats runs/kt4/control-{1,2,3}
python -m judging.experiments --bridge runs/kt4/bridge
python -m unittest discover -s tests -v
ruff check .
```

Реплей печатает восстановленные этапы, решение и `matches`. Код 0 означает совпадение, 1 — расхождение, 2 — неверный вход. Для полного пересчёта отчёта без изменения архива используйте временную копию. Код 1 ожидается для complete/fail.

```bash
copy=$(mktemp -d)
cp "$run"/{manifest.json,attempts.jsonl,outcome.json} "$copy/"
python -m harness report --run "$copy" || test "$?" -eq 1
diff "$run/report.md" "$copy/report.md"
```

### Ревью без изменения архива

В дашборде выберите полный батч судьи и вкладку «Ревью». Очередь относится ко всему запуску. Для каждой пары показаны оба ответа, правила, порядок X/Y и объяснения. Скачайте бланк JSON. Эксперт заполняет поля со значением null, добавляет обязательные комментарии и загружает файл для проверки. Дашборд проверяет привязку к запуску, полноту и пороги без записи на диск. Для пересчёта отчёта с заполненным бланком используйте временную копию из примера выше и команду `python -m harness report --run "$copy" --review review.json`.

### Phoenix на своей машине

```bash
docker compose up -d
# После готовности http://127.0.0.1:6006
python -m judging.telemetry --run runs/kt4/control-1/rubric --case-id 17
```

В [Phoenix](http://127.0.0.1:6006) выберите проект `llm-judge`. Выберите интервал, включающий дату из manifest.json. Команда загружает исходный трейс с сохранёнными timestamp и ID. Для импорта всех пар батча уберите `--case-id 17`. В дашборде файлы spans.jsonl.gz читаются напрямую без распаковки. Для поиска по ID из терминала используйте `gzip -dc runs/kt4/control-1/rubric/spans.jsonl.gz | grep '<trace_id>'`.

Отдельная команда `python -m judging.replay` выводит ID трёх новых трейсов `replay.evaluate_pair`. Единственный сетевой адрес этой демонстрации — локальный Phoenix. Время относится к исполнению реплея. Поле `source_trace_id` ведёт к реконструкции КТ-3. Исходные ответы находятся в `recorded_attempt`. Для полностью автономной работы используйте `harness replay` выше. Остановка — `docker compose down`, том сохраняется. Порт без авторизации предназначен только для локальной синтетики.

### Протокол новых измерений (платно)

Ключ передавайте через защищённое окружение OPENAI_API_KEY или скрытый ввод run_luna.py. Команда ниже выполняет все четыре цикла по очереди и запускает оба расчёта. Нужен свежий каталог. Профиль bridge использует базовый файл правил 0.3.

```bash
python run_luna.py runs/new-kt4 --kt4-series --phoenix
```

При обрыве изучите outcome и добавьте `--resume` к той же команде в пределах дедлайна. Серия продолжает работу при нарушениях качества полного судьи, но останавливается при сбое запуска или непригодном ориентире. По окончании можно повторить только бесплатный анализ.

```bash
python -m judging.experiments --repeats runs/new-kt4/control-{1,2,3}
python -m judging.experiments --bridge runs/new-kt4/bridge
```

Для одного платного цикла используйте, например, `python run_luna.py runs/one-control --stream --phoenix`. Флаг `--stream` включает SSE и замер до первого непустого delta.content, сохраняет итоговый usage при его наличии. Без флага действует протокол КТ-3 для изоляции эффекта промпта и правил. `--phoenix` включает фоновую отправку. Локальный `spans.jsonl` пишется независимо от флага. Найти путь пары можно через `grep '<trace_id>' runs/new-kt4/control-1/rubric/spans.jsonl`. После возобновления на другом раннере нужны локальные журналы обоих процессов. Новые каталоги игнорируются Git до проверки на секреты.

## Результаты КТ-4

Три полных цикла с SSE, один и тот же замороженный набор. На каждом запуске baseline и control обработали 135 доменных пар, пропустили 15 и отдельно прошли по две диагностики полного судьи. Все три control завершились со статусом complete/fail.

| Цикл | Верно baseline | Верно control | Покрытие control | P95 TTFT / E2E control, с | Цена цикла по usage, USD |
|---|---:|---:|---:|---:|---:|
| [1](runs/kt4/control-1/rubric/report.md) | 68 | 83 | 110/135 | 5,361 / 128,350 | 0,114711 |
| [2](runs/kt4/control-2/rubric/report.md) | 74 | 84 | 117/135 | 7,896 / 217,025 | 0,092412 |
| [3](runs/kt4/control-3/rubric/report.md) | 68 | 84 | 111/135 | 8,531 / 227,496 | 0,091936 |

Средняя строгая Accuracy control 61,98 % против 51,85 % у baseline. [Разброс и парный bootstrap](design_doc_template-4.md#65-три-повтора-кт-4). [Дополнительная оценка v2/0.3](runs/kt4/bridge/rubric/report.md) использует протокол КТ-3 без SSE. В исходных 152 строках нет отложенной части.

## Holdout — подготовка новой проверки

[30 новых синтетических пар](holdout/holdout.jsonl) созданы после основных экспериментов. Пока нет экспертных оценок и измерений. Сначала согласуйте с преподавателем, подходит ли такой дополнительный набор. Протокол описан в §5.7 дизайн-дока.

1. Передайте двум экспертам по одному файлу — [бланк 1](holdout/expert_1.csv) и [бланк 2](holdout/expert_2.csv). Обоим нужны [рубрика](prompts/rubric-v0.3.2.txt) и [критические ошибки](prompts/critical-codes-v0.3.2.txt). Для каждого эксперта предусмотрено 54 строки, по два ответа на 27 вопросов. Порядок X/Y у экспертов разный. Три пропуска проверит харнесс.
2. Работайте по отдельности до сдачи обоих бланков. Включите перенос текста. Заполняйте только пять последних столбцов, сохраните порядок строк и формат CSV с разделителем `;` в UTF-8. Оцените `factuality`, `policy`, `tone` целыми от 0 до 2. В `code` поставьте `-` при отсутствии критической ошибки либо C1, C2, C3 латиницей. При критической ошибке нужны `policy=0`, ID правила и краткое объяснение в последнем столбце. Если фактов не хватает, оставьте строку незавершённой и сообщите координатору. Не угадывайте ответ.
3. Сохраните заполненные файлы в `holdout/` под исходными именами. Выполните `python -m judging.holdout merge`. Если оценки расходятся, программа создаст `holdout/consensus.csv`. Совместно заполните в нём последние пять столбцов для спорных ответов. Обоснование обязательно для каждого решения. При полном согласии этот файл не требуется.
4. Выполните бесплатные команды ниже. Сохраните хеш и исходные оценки до просмотра предсказаний. Повторная заморозка поверх существующих файлов запрещена.

```bash
python -m judging.holdout freeze
python -m judging.holdout check
```

**Платный этап требует отдельного согласования.** После заморозки команда `python run_luna.py runs/new-holdout --holdout-series --phoenix` запустит три цикла baseline и control. Без Phoenix уберите последний флаг. Оценка расходов приведена в §5.7. В дашборде выберите `new-holdout/control-1/rubric`. Для бесплатного анализа после запуска сохраните также файлы `holdout/frozen.jsonl` и `holdout/frozen.sha256`.

```bash
python -m judging.experiments --repeats runs/new-holdout/control-{1,2,3}
python -m harness replay --run runs/new-holdout/control-1/rubric --case-id 153
```

## Архив КТ-3

`python kt3.py` запускает семь сценариев с имитацией HTTP и S3. Затем [тест архива](tests/test_archive.py) разбирает реальные ответы OpenAI, проверяет решения и побайтно сверяет девять отчётов во временной папке. [Протокол](runs/kt3-openai-luna-800/scenarios.log). Команда `python -m judging.experiments` пересчитывает эффект арбитража, повторов и интервалы разностей. Полный набор тестов — `python -m unittest discover -s tests -v`. При первом запуске tiktoken может скачать словарь.

### Результаты КТ-3

| Цикл | Baseline | Судья | Покрытие | κ | Журнал судьи |
|---|---:|---:|---:|---:|---|
| [Control](runs/kt3-openai-luna-800/README.md) | 69/135 | 84/135 | 110/135 | 0,6358 | [JSONL](runs/kt3-openai-luna-800/rubric/attempts.jsonl) |
| [Calibrated](runs/luna-calibrated-05/rubric/report.md) | 72/135 | 82/135 | 116/135 | 0,5469 | [JSONL](runs/luna-calibrated-05/rubric/attempts.jsonl) |
| [Retry](runs/luna-retry-03/rubric/report.md) | 75/135 | 83/135 | 113/135 | 0,5891 | [JSONL](runs/luna-retry-03/rubric/attempts.jsonl) |

Все три цикла завершены. Судья не прошёл пороги качества. [Сравнение и ограничения](design_doc_template-4.md#63-сравнение-экспериментов) · [Ответы на вопросы](design_doc_template-4.md#10-ответы-на-открытые-вопросы)

В каждом каталоге цикла [runs](runs/) есть baseline, diagnostics и rubric. Внутри этапа хранятся параметры и эталоны в `manifest.json`, входные бюджеты в `input_tokens.json`, исходные ответы и расходы в `attempts.jsonl`, решения в `results.jsonl`, метрики в `report.md` и статус в `outcome.json`. Во время нового запуска журнал пишется по одной паре в `attempts/` для возобновления после сбоя.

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
