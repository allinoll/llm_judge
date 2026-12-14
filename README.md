# llm_judge · КТ-4

GPT‑6 Luna через OpenAI сравнивает ответы поддержки Ozon. Из 150 пар 135 оцениваем по `consensus.winner`, 15 пропускаем до обращения к модели. Два диагностических примера считаем отдельно. [Дизайн-док](design_doc_template-4.md) · [Схема оценки](ADR-001.md) · [Выбор Luna](ADR-003.md) · [Eval set](eval.jsonl)

## Демонстрация КТ-4 без ключа

Python 3.12, Linux/macOS, запуск из корня проекта. Для просмотра архива достаточно Streamlit. Установка зависимостей и первая загрузка образа требуют сети. [Выбор Phoenix](ADR-002.md) · [Разборы](design_doc_template-4.md#94-три-провала-control) · [Реальные трейсы](runs/kt4/control-1/rubric/spans.jsonl.gz) · [Реконструкции КТ-3](runs/reconstructed/).

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m streamlit run dashboard.py --server.address 127.0.0.1 --browser.gatherUsageStats false
```

Откройте [дашборд](http://127.0.0.1:8501). Выберите `kt4/control-1/rubric`, вкладку «Пары и трейсы» и №17, №38 или №4. Для сравнения с реконструкциями выберите `kt3-openai-luna-800/rubric` и №5, №3 или №12. В «Запусках» сравниваются полные батчи, остальные вкладки реагируют на фильтры. Для старых данных TTFT и E2E пары неизвестны. В новых запусках дашборд показывает долю полных трейсов завершённых пар. Для неполного трейса откройте карточку пары, чтобы увидеть причину исключения из E2E. В диагностических батчах на вкладке качества проверяются условия №151 и №152, общие метрики приведены для справки.

В другом терминале с активным окружением выполните следующие команды.

```bash
run=runs/kt4/control-1/rubric
python -m harness replay --run "$run" --case-id 17
python -m judging.experiments --repeats runs/kt4/control-{1,2,3}
python -m judging.experiments --bridge runs/kt4/bridge
python -m unittest discover -s tests -v
ruff check .
```

Реплей использует записанные ответы. В архивах указан идентификатор `gpt-6-luna` без фиксированного snapshot. Повторный платный запуск может дать другие ответы.

Реплей печатает восстановленные этапы, решение и `matches`. Код 0 означает совпадение, 1 — расхождение, 2 — неверный вход, включая расхождение хешей манифеста или запрошенной модели с журналом. Команда `report` также проверяет хеши до записи файлов. При отсутствии итогового решения обязательной пары или сохранённом статусе `incomplete` пересчёт возвращает код 3. Для полного пересчёта отчёта без изменения архива используйте временную копию. Код 1 ожидается для complete/fail.

```bash
copy=$(mktemp -d)
cp "$run"/{manifest.json,attempts.jsonl,outcome.json} "$copy/"
python -m harness report --run "$copy" || test "$?" -eq 1
diff "$run/report.md" "$copy/report.md"
```

### Ревью без изменения архива

[Автоматизированная проверка control-1](review-control-1.automated.json) подтвердила основания для 173 из 217 ответов (79,72 % при цели 95 %). Все 142 объяснения нейтральны. [Примеры с ID трейсов](design_doc_template-4.md#автоматизированная-проверка-control-1). Для сверки оценок с журналом и пересчёта долей запустите `python -m judging.review_audit`. Этот JSON не принимается как ручное ревью.


В дашборде выберите полный батч судьи и вкладку «Ревью». Очередь относится ко всему запуску. Для каждой пары показаны оба ответа, правила, порядок X/Y и объяснения. Скачайте бланк JSON или откройте [готовый бланк для kt4/control-1/rubric](review-control-1.template.json). Эксперт заполняет поля со значением null, добавляет обязательные комментарии и загружает файл для проверки. Дашборд проверяет привязку к запуску, полноту и пороги без записи на диск. Для пересчёта отчёта с заполненным бланком используйте временную копию из примера выше и команду `python -m harness report --run "$copy" --review review.json`.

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

Для сравнения всех запусков используем фиксированный [курс Банка России на 12.12.2026](https://www.cbr.ru/currency_base/daily/?UniDbQuery.Posted=True&UniDbQuery.To=12.12.2026) — 82,7937 ₽ за доллар. Исходные поля `cost_usd` и `pricing_usd_per_million` хранятся в валюте API.

| Цикл | Верно baseline | Верно control | Покрытие control | P95 TTFT / E2E control, с | Цена цикла по usage, ₽ |
|---|---:|---:|---:|---:|---:|
| [1](runs/kt4/control-1/rubric/report.md) | 68 | 83 | 110/135 | 5,361 / 128,350 | 9,4973 |
| [2](runs/kt4/control-2/rubric/report.md) | 74 | 84 | 117/135 | 7,896 / 217,025 | 7,6512 |
| [3](runs/kt4/control-3/rubric/report.md) | 68 | 84 | 111/135 | 8,531 / 227,496 | 7,6117 |

Средняя строгая Accuracy control 61,98 % против 51,85 % у baseline. [Разброс и парный bootstrap](design_doc_template-4.md#65-три-повтора-кт-4). [Дополнительная оценка v2/0.3](runs/kt4/bridge/rubric/report.md) использует протокол КТ-3 без SSE. В исходных 152 строках нет отложенной части.

## Holdout — результаты и воспроизведение

На [30 новых парах](holdout/holdout.jsonl) провели три цикла с SSE. Каждый раз оценили 27 пар и пропустили три вне домена. **Baseline выиграл** по средней строгой Accuracy (98,77 % против 86,42 %) и стоил примерно в 10 раз дешевле. [Сравнение и ограничения](design_doc_template-4.md#67-результаты-на-отложенной-выборке) · [Статистика](runs/new-holdout/summary.txt) · [Отчёт первого цикла](runs/new-holdout/control-1/rubric/report.md).

Команда утвердила [единую разметку](holdout/team.csv) в порядке X/Y первого бланка. Индивидуальные оценки не собирались, поэтому согласие экспертов не измерено. Команда `python -m judging.holdout freeze-team` уже создала эталон. Для проверки оставьте рядом team.csv, исходные пары, frozen.jsonl и frozen.sha256. В дашборде выберите `new-holdout/control-1/rubric`. Бесплатная проверка и реплей спорного случая №169 выполняются из корня проекта.

```bash
python -m judging.holdout check
python -m judging.experiments --repeats runs/new-holdout/control-{1,2,3}
python -m harness replay --run runs/new-holdout/control-1/rubric --case-id 169
```

Новая платная серия требует отдельного каталога, например `python run_luna.py runs/holdout-repeat --holdout-series`. Для новой независимой оценки потребуется свежая выборка. Для двух раздельных бланков по-прежнему доступны команды `merge` и `freeze` в отдельной папке с исходными данными. Повторная заморозка поверх архива запрещена.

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
